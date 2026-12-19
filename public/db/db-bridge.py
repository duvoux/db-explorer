#!/usr/bin/env python3
"""Local bridge between https://duvoux.net/db and your databases.

    python3 db-bridge.py [--port 8795] [--write] [--origin URL] [--no-default-origin]
                         [--store FILE | --no-store] [--max-rows 1000] [--timeout 30]

It opens your databases with their usual Python drivers and exposes them on http://127.0.0.1:<port>
to the /db page only:
  - engines: PostgreSQL, MySQL / MariaDB, SQLite, MongoDB, DynamoDB (boto3, your AWS profiles), Redis.
    Drivers are optional: the bridge loads those installed and tells the page what is missing
    (pip3 install "psycopg[binary]" pymysql pymongo redis boto3). SQLite needs nothing;
  - listens on 127.0.0.1, answers only Host 127.0.0.1/localhost (no DNS rebinding);
  - answers only the allowed origin (https://duvoux.net) with CORS; --origin adds another page
    (e.g. your own build of it on localhost), --no-default-origin then drops duvoux.net;
  - every request needs the random token printed at start (Authorization: Bearer);
  - read-only by default: SQL runs in read-only transactions (and only SELECT, WITH, SHOW, EXPLAIN,
    DESCRIBE, VALUES, read PRAGMAs pass), SQLite files are opened read-only, MongoDB only finds,
    aggregates (without $out / $merge), counts and explains, DynamoDB only Query, Scan, PartiQL SELECT
    and Describe, Redis only read commands. --write allows changes, each one confirmed in the page
    (DROP, TRUNCATE, DELETE or UPDATE without WHERE, FLUSHDB… by typing the connection's name);
  - passwords: typed in the page once, then kept by this bridge only (your OS keychain if the
    `keyring` package is installed, otherwise ~/.config/db-explorer/connections.json, mode 600),
    or read where your tools already keep them: ~/.pgpass, PGPASSWORD, ~/.my.cnf, MYSQL_PWD,
    REDISCLI_AUTH, or an environment variable you name. The page never gets them back;
  - optional tunnels: SSH (your ssh client, keys or agent: ssh -L) or AWS SSM port forwarding
    (aws ssm start-session, needs the session-manager-plugin);
  - nothing is logged but the connection names, and for changes the statement's verb and row count:
    never a password, a value or a query.
Nothing goes through duvoux.net: the page talks to this bridge from your browser.
Stop it with Ctrl+C. Python 3.8+.

Adding an engine: subclass Engine (or SqlEngine for a SQL database: catalog queries, quoting and
parameter style), implement open / tree / query / browse (and edit, explain, relations if it can),
then add it to ENGINES. The page builds its connection form from `fields`.
"""

import argparse
import base64
import datetime
import decimal
import hmac
import importlib
import json
import math
import os
import re
import secrets
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, urlsplit

VERSION = "1"
PAGE = "https://duvoux.net/db"
MAX_BODY = 4 * 1024 * 1024
CELL_MAX = 20000  # characters of one value sent to the page
CONF_DIR = os.path.join(os.path.expanduser("~"), ".config", "db-explorer")
ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class Denied(Exception):
    """Refused by the bridge (read-only, not confirmed…): HTTP 403"""


class NeedConfirm(Exception):
    """A change the page must confirm first: HTTP 409 with what to confirm"""

    def __init__(self, kind, what):
        super().__init__(f"confirm this {kind}")
        self.kind, self.what = kind, what


def now():
    return datetime.datetime.now().strftime("%H:%M:%S")


# ── Values → JSON ──────────────────────────────────────────────────────────────────────────────────────────────────

def cell(v):
    """One value of a driver as JSON: dates as ISO text, decimals and big integers as text, bytes as \\x hex"""
    if v is None or isinstance(v, bool):
        return v
    if isinstance(v, int):
        return v if abs(v) < 2 ** 53 else str(v)
    if isinstance(v, float):
        return v if math.isfinite(v) else str(v)
    if isinstance(v, str):
        return v if len(v) <= CELL_MAX else v[:CELL_MAX] + "…"
    if isinstance(v, decimal.Decimal):
        if v == v.to_integral_value() and abs(v) < 2 ** 53:
            return int(v)
        return str(v)
    if isinstance(v, (datetime.datetime, datetime.date, datetime.time)):
        return v.isoformat()
    if isinstance(v, datetime.timedelta):
        return str(v)
    if isinstance(v, (bytes, bytearray, memoryview)):
        b = bytes(v)
        return "\\x" + b[: CELL_MAX // 2].hex() + ("…" if len(b) > CELL_MAX // 2 else "")
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, dict):
        return {str(k): cell(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set, frozenset)):
        return [cell(x) for x in (sorted(v, key=str) if isinstance(v, (set, frozenset)) else v)]
    return str(v)


# ── SQL text: split, classify ──────────────────────────────────────────────────────────────────────────────────────

def split_sql(text):
    """Statements of a script, split on ; outside strings, quoted names, $$ bodies and comments"""
    out, cur, i, n = [], [], 0, len(text)
    while i < n:
        c = text[i]
        if c in "'\"`":
            j = i + 1
            while j < n:
                if text[j] == c:
                    if j + 1 < n and text[j + 1] == c:
                        j += 2
                        continue
                    break
                if text[j] == "\\" and c != '"':
                    j += 1
                j += 1
            cur.append(text[i:j + 1])
            i = j + 1
        elif text.startswith("--", i) or c == "#":
            j = text.find("\n", i)
            j = n if j < 0 else j
            cur.append(text[i:j])
            i = j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            cur.append(text[i:j])
            i = j
        elif c == "$":
            m = re.match(r"\$[A-Za-z_]*\$", text[i:])
            if m:
                tag = m.group(0)
                j = text.find(tag, i + len(tag))
                j = n if j < 0 else j + len(tag)
                cur.append(text[i:j])
                i = j
            else:
                cur.append(c)
                i += 1
        elif c == ";":
            s = "".join(cur).strip()
            if s:
                out.append(s)
            cur = []
            i += 1
        else:
            cur.append(c)
            i += 1
    s = "".join(cur).strip()
    if s:
        out.append(s)
    return [x for x in out if sql_words(x)]


def sql_words(stmt):
    """The statement's words in upper case, without comments, strings and quoted names"""
    s = re.sub(r"--[^\n]*|#[^\n]*|/\*.*?\*/", " ", stmt, flags=re.S)
    s = re.sub(r"\$([A-Za-z_]*)\$.*?\$\1\$", " '' ", s, flags=re.S)
    s = re.sub(r"'(?:[^'\\]|\\.|'')*'|\"(?:[^\"]|\"\")*\"|`(?:[^`]|``)*`", " '' ", s, flags=re.S)
    return re.findall(r"[A-Za-z_][A-Za-z0-9_$]*|=", s.upper())


READ_FIRST = {"SELECT", "WITH", "SHOW", "EXPLAIN", "DESCRIBE", "DESC", "VALUES", "TABLE", "PRAGMA"}
WRITE_ANYWHERE = {"INSERT", "UPDATE", "DELETE", "MERGE", "CREATE", "DROP", "ALTER", "TRUNCATE", "GRANT", "REVOKE",
                  "INTO", "OUTFILE", "DUMPFILE", "ATTACH", "DETACH"}
# Functions that change something although a SELECT calls them
WRITE_FUNCS = {"NEXTVAL", "SETVAL", "PG_TERMINATE_BACKEND", "PG_CANCEL_BACKEND", "PG_RELOAD_CONF", "PG_ROTATE_LOGFILE",
               "SET_CONFIG", "LO_IMPORT", "LO_EXPORT", "LO_UNLINK", "LO_CREATE", "DBLINK", "DBLINK_EXEC",
               "PG_FILE_WRITE", "PG_ADVISORY_LOCK", "GET_LOCK", "RELEASE_LOCK"}


def sql_kind(stmt):
    """read | write | destructive (DROP, TRUNCATE, DELETE / UPDATE without WHERE, ALTER … DROP)"""
    w = sql_words(stmt)
    if not w:
        return "read"
    first = w[0]
    if first == "EXPLAIN":
        rest = w[1:]
        opts = []
        while rest and rest[0] in {"ANALYZE", "ANALYSE", "VERBOSE", "FORMAT", "COSTS", "BUFFERS", "QUERY", "PLAN",
                                    "EXTENDED", "PARTITIONS", "TREE", "JSON", "TRADITIONAL", "TEXT", "=", "TRUE",
                                    "FALSE", "ON", "OFF", "SETTINGS", "WAL", "TIMING", "SUMMARY"}:
            opts.append(rest.pop(0))
        if "ANALYZE" in opts or "ANALYSE" in opts:  # EXPLAIN ANALYZE runs the statement
            return sql_kind(" ".join(x for x in rest if x != "="))
        return "read"
    if first == "PRAGMA":
        return "write" if "=" in w else "read"
    if first in {"DROP", "TRUNCATE"} or (first == "ALTER" and "DROP" in w):
        return "destructive"
    if first in {"DELETE", "UPDATE"} and "WHERE" not in w:
        return "destructive"
    if first not in READ_FIRST:
        return "write"
    if WRITE_ANYWHERE & set(w) or WRITE_FUNCS & set(w):
        return "write"
    if "FOR" in w and ("UPDATE" in w or "SHARE" in w):
        return "write"
    return "read"


def verb(stmt):
    w = sql_words(stmt)
    return " ".join(w[:2]) if w and w[0] in {"CREATE", "DROP", "ALTER"} else (w[0] if w else "?")


# ── Relaxed JSON (MongoDB shell arguments) ────────────────────────────────────────────────────────────────────────

class Relaxed:
    """Parses the arguments of a mongo shell call: unquoted keys, 'single quotes', trailing commas, /regex/,
    ObjectId("…"), ISODate("…"), new Date("…"), NumberLong / NumberInt / NumberDecimal, UUID("…"), Timestamp"""

    def __init__(self, s):
        self.s, self.i = s, 0

    def err(self, msg):
        raise ValueError(f"{msg} at character {self.i + 1}: …{self.s[max(0, self.i - 15):self.i + 15]}…")

    def ws(self):
        while self.i < len(self.s):
            if self.s[self.i].isspace():
                self.i += 1
            elif self.s.startswith("//", self.i):
                j = self.s.find("\n", self.i)
                self.i = len(self.s) if j < 0 else j
            elif self.s.startswith("/*", self.i):
                j = self.s.find("*/", self.i)
                self.i = len(self.s) if j < 0 else j + 2
            else:
                break

    def peek(self):
        self.ws()
        return self.s[self.i] if self.i < len(self.s) else ""

    def eat(self, c):
        if self.peek() != c:
            self.err(f"expected {c!r}")
        self.i += 1

    def value(self):
        c = self.peek()
        if c == "{":
            self.i += 1
            d = {}
            while self.peek() != "}":
                k = self.string() if self.peek() in "'\"" else self.ident()
                self.eat(":")
                d[k] = self.value()
                if self.peek() == ",":
                    self.i += 1
                elif self.peek() != "}":
                    self.err("expected , or }")
            self.i += 1
            return d
        if c == "[":
            self.i += 1
            a = []
            while self.peek() != "]":
                a.append(self.value())
                if self.peek() == ",":
                    self.i += 1
                elif self.peek() != "]":
                    self.err("expected , or ]")
            self.i += 1
            return a
        if c in "'\"":
            return self.string()
        if c == "/":
            return self.regex()
        if c == "-" or c.isdigit() or c == ".":
            m = re.match(r"-?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?", self.s[self.i:])
            if not m:
                self.err("bad number")
            self.i += m.end()
            t = m.group(0)
            return float(t) if re.search(r"[.eE]", t) else int(t)
        word = self.ident()
        if word == "new":
            word = self.ident()
        consts = {"true": True, "false": False, "null": None, "undefined": None}
        if word in consts:
            return consts[word]
        if self.peek() != "(":
            self.err(f"unknown word {word}")
        self.i += 1
        args = []
        while self.peek() != ")":
            args.append(self.value())
            if self.peek() == ",":
                self.i += 1
        self.i += 1
        return self.call(word, args)

    def call(self, name, args):
        from bson import Decimal128, Int64, ObjectId, Timestamp
        a = args[0] if args else None
        if name == "ObjectId":
            return ObjectId(a) if a else ObjectId()
        if name in ("ISODate", "Date"):
            if a is None:
                return datetime.datetime.now(datetime.timezone.utc)
            if isinstance(a, (int, float)):
                return datetime.datetime.fromtimestamp(a / 1000, datetime.timezone.utc)
            t = str(a).replace("Z", "+00:00")
            d = datetime.datetime.fromisoformat(t if "T" in t or len(t) > 10 else t + "T00:00:00+00:00")
            return d if d.tzinfo else d.replace(tzinfo=datetime.timezone.utc)
        if name in ("NumberLong", "Long"):
            return Int64(int(a))
        if name in ("NumberInt", "Int32"):
            return int(a)
        if name in ("NumberDecimal", "Decimal128"):
            return Decimal128(str(a))
        if name == "UUID":
            return uuid.UUID(str(a))
        if name == "Timestamp":
            return Timestamp(int(args[0]), int(args[1]) if len(args) > 1 else 0)
        self.err(f"unknown function {name}()")

    def ident(self):
        self.ws()
        m = re.match(r"[A-Za-z_$][A-Za-z0-9_$.]*", self.s[self.i:])
        if not m:
            self.err("expected a name or value")
        self.i += m.end()
        return m.group(0)

    def string(self):
        q = self.s[self.i]
        self.i += 1
        out = []
        while self.i < len(self.s) and self.s[self.i] != q:
            c = self.s[self.i]
            if c == "\\" and self.i + 1 < len(self.s):
                self.i += 1
                c = {"n": "\n", "t": "\t", "r": "\r", "0": "\0"}.get(self.s[self.i], self.s[self.i])
                if self.s[self.i] == "u":
                    c = chr(int(self.s[self.i + 1:self.i + 5], 16))
                    self.i += 4
            out.append(c)
            self.i += 1
        if self.i >= len(self.s):
            self.err("unterminated string")
        self.i += 1
        return "".join(out)

    def regex(self):
        from bson.regex import Regex
        m = re.match(r"/((?:[^/\\\n]|\\.)+)/([imxs]*)", self.s[self.i:])
        if not m:
            self.err("bad regex")
        self.i += m.end()
        return Regex(m.group(1), m.group(2))

    def args(self):
        """Comma-separated values up to the closing parenthesis (already past the opening one)"""
        out = []
        while self.peek() != ")":
            if not self.peek():
                self.err("missing )")
            out.append(self.value())
            if self.peek() == ",":
                self.i += 1
        self.i += 1
        return out


MONGO_READ = {"find", "findOne", "aggregate", "countDocuments", "count", "estimatedDocumentCount", "distinct",
              "getIndexes", "stats"}
MONGO_WRITE = {"insertOne", "insertMany", "updateOne", "updateMany", "replaceOne", "deleteOne", "deleteMany",
               "createIndex", "dropIndex", "drop", "findOneAndUpdate", "findOneAndDelete", "findOneAndReplace"}
MONGO_CURSOR = {"sort", "limit", "skip", "projection", "hint", "explain", "toArray", "pretty", "count", "batchSize",
                "maxTimeMS", "collation", "comment", "allowDiskUse"}


def parse_mongo(text):
    """db.coll.op(args).sort(…).limit(n)… → (collection, op, args, cursor modifiers); also show dbs / show collections"""
    t = text.strip().rstrip(";").strip()
    m = re.fullmatch(r"show\s+(dbs|databases|collections|tables)", t, re.I)
    if m:
        return None, "show " + m.group(1).lower(), [], []
    m = re.match(r"db\s*\.\s*getCollection\s*\(\s*(['\"])(.+?)\1\s*\)\s*\.\s*([A-Za-z]+)\s*\(", t) or \
        re.match(r"db\s*\.\s*([A-Za-z0-9_$-]+(?:\.[A-Za-z0-9_$-]+)*?)\s*\.\s*([A-Za-z]+)\s*\(", t)
    if not m:
        raise ValueError("expected db.<collection>.<operation>(…), e.g. db.users.find({age: {$gt: 30}}).limit(20)")
    coll, op = (m.group(2), m.group(3)) if m.lastindex == 3 else (m.group(1), m.group(2))
    p = Relaxed(t)
    p.i = m.end()
    args = p.args()
    mods = []
    while p.peek() == ".":
        p.i += 1
        name = p.ident()
        p.eat("(")
        mods.append((name, p.args()))
    if p.peek():
        p.err("unexpected text")
    return coll, op, args, mods


def mongo_kind(op, args):
    if op in MONGO_READ:
        if op == "aggregate" and any(isinstance(s, dict) and ({"$out", "$merge"} & set(s)) for s in (args[0] if args else [])):
            return "write"
        return "read"
    if op not in MONGO_WRITE:
        raise ValueError(f"unknown operation {op}: {', '.join(sorted(MONGO_READ | MONGO_WRITE))}")
    if op in ("drop", "dropIndex") or (op in ("deleteMany", "updateMany") and (not args or args[0] == {})):
        return "destructive"
    return "write"


# ── Redis commands ─────────────────────────────────────────────────────────────────────────────────────────────────

REDIS_READ = set("""GET MGET GETRANGE STRLEN EXISTS TYPE TTL PTTL EXPIRETIME PEXPIRETIME KEYS SCAN RANDOMKEY DBSIZE INFO
HGET HMGET HGETALL HKEYS HVALS HLEN HEXISTS HSCAN HSTRLEN HRANDFIELD LRANGE LLEN LINDEX LPOS SMEMBERS SISMEMBER
SMISMEMBER SCARD SSCAN SRANDMEMBER SINTER SUNION SDIFF SINTERCARD ZRANGE ZRANGEBYSCORE ZREVRANGE ZREVRANGEBYSCORE
ZRANGEBYLEX ZREVRANGEBYLEX ZCARD ZSCORE ZMSCORE ZRANK ZREVRANK ZCOUNT ZLEXCOUNT ZSCAN ZRANDMEMBER ZINTER ZUNION ZDIFF
XRANGE XREVRANGE XLEN XPENDING GETBIT BITCOUNT BITPOS BITFIELD_RO PFCOUNT GEOPOS GEODIST GEOHASH GEOSEARCH GEORADIUS_RO
GEORADIUSBYMEMBER_RO DUMP TIME PING ECHO LASTSAVE ROLE LOLWUT JSON.GET JSON.MGET JSON.TYPE JSON.STRLEN JSON.ARRLEN
JSON.OBJKEYS JSON.OBJLEN FT._LIST FT.INFO FT.SEARCH FT.AGGREGATE TS.GET TS.RANGE TS.REVRANGE TS.INFO SUBSTR
LCS SORT_RO TOUCH""".split())
REDIS_READ_SUB = {("CONFIG", "GET"), ("CLIENT", "LIST"), ("CLIENT", "INFO"), ("CLIENT", "GETNAME"), ("CLIENT", "ID"),
                  ("MEMORY", "USAGE"), ("MEMORY", "STATS"), ("MEMORY", "DOCTOR"), ("OBJECT", "ENCODING"),
                  ("OBJECT", "FREQ"), ("OBJECT", "IDLETIME"), ("OBJECT", "REFCOUNT"), ("XINFO", "STREAM"),
                  ("XINFO", "GROUPS"), ("XINFO", "CONSUMERS"), ("CLUSTER", "INFO"), ("CLUSTER", "NODES"),
                  ("CLUSTER", "SLOTS"), ("CLUSTER", "SHARDS"), ("CLUSTER", "KEYSLOT"), ("ACL", "WHOAMI"),
                  ("ACL", "LIST"), ("ACL", "USERS"), ("COMMAND", "COUNT"), ("COMMAND", "INFO"), ("COMMAND", "DOCS"),
                  ("FUNCTION", "LIST"), ("SCRIPT", "EXISTS"), ("SLOWLOG", "GET"), ("SLOWLOG", "LEN"),
                  ("LATENCY", "LATEST"), ("MODULE", "LIST"), ("PUBSUB", "CHANNELS"), ("PUBSUB", "NUMSUB")}
# Never: they block, take over the connection, stop or reconfigure the server
REDIS_DENY = set("""SHUTDOWN DEBUG MONITOR SUBSCRIBE PSUBSCRIBE SSUBSCRIBE SYNC PSYNC REPLICAOF SLAVEOF FAILOVER
BLPOP BRPOP BRPOPLPUSH BLMOVE BLMPOP BZPOPMIN BZPOPMAX BZMPOP WAIT WAITAOF MULTI EXEC DISCARD WATCH UNWATCH AUTH HELLO
SELECT QUIT RESET""".split())
REDIS_DESTRUCTIVE = {"FLUSHDB", "FLUSHALL", "SWAPDB", "CONFIG", "MODULE", "ACL", "MIGRATE", "CLIENT", "SCRIPT",
                     "FUNCTION", "CLUSTER", "BGREWRITEAOF", "BGSAVE", "SAVE", "LATENCY", "SLOWLOG", "MEMORY"}


def redis_kind(args):
    c = args[0].upper()
    sub = args[1].upper() if len(args) > 1 else ""
    if c in REDIS_DENY or (c == "XREAD" or c == "XREADGROUP") and "BLOCK" in (a.upper() for a in args):
        hint = " (choose the database in the tree)" if c == "SELECT" else ""
        raise Denied(f"{c} is not available from the page{hint}")
    if c in REDIS_READ or (c, sub) in REDIS_READ_SUB or (c in ("XREAD",)):
        return "read"
    return "destructive" if c in REDIS_DESTRUCTIVE else "write"


# ── Passwords: keychain or store, ~/.pgpass, ~/.my.cnf, environment ───────────────────────────────────────────────

def pgpass_has(host, port, db, user):
    path = os.environ.get("PGPASSFILE") or os.path.join(os.path.expanduser("~"), ".pgpass")
    try:
        lines = open(path, encoding="utf-8").read().splitlines()
    except OSError:
        return False
    for line in lines:
        if not line.strip() or line.startswith("#"):
            continue
        parts = re.split(r"(?<!\\):", line, maxsplit=4)
        if len(parts) != 5:
            continue
        want = [host or "localhost", str(port or 5432), db or "*", user or "*"]
        if all(p == "*" or p.replace("\\:", ":") == w for p, w in zip(parts[:4], want)):
            return True
    return False


def pgpass_entries():
    path = os.environ.get("PGPASSFILE") or os.path.join(os.path.expanduser("~"), ".pgpass")
    try:
        lines = open(path, encoding="utf-8").read().splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        parts = re.split(r"(?<!\\):", line, maxsplit=4)
        if len(parts) == 5 and not line.startswith("#") and parts[0] != "*":
            out.append({"host": parts[0], "port": int(parts[1]) if parts[1].isdigit() else 5432,
                        "database": "" if parts[2] == "*" else parts[2], "user": "" if parts[3] == "*" else parts[3]})
    return out


def mycnf_client():
    """[client] section of ~/.my.cnf (host, user, port, whether a password is there)"""
    path = os.path.join(os.path.expanduser("~"), ".my.cnf")
    out, sect = {}, ""
    try:
        for line in open(path, encoding="utf-8"):
            line = line.strip()
            if line.startswith("["):
                sect = line.strip("[]").strip().lower()
            elif sect in ("client", "mysql") and "=" in line and not line.startswith(("#", ";")):
                k, v = line.split("=", 1)
                out[k.strip().lower()] = v.strip().strip("'\"")
    except OSError:
        return None
    return out


class Keyring:
    """The OS keychain through the optional `keyring` package, else None"""
    mod = None

    @classmethod
    def load(cls, disabled):
        if disabled:
            return
        try:
            import keyring
            from keyring.backends import fail
            if isinstance(keyring.get_keyring(), fail.Keyring):
                return
            cls.mod = keyring
        except Exception:  # noqa: BLE001 - not installed, or no usable backend
            cls.mod = None

    @classmethod
    def get(cls, cid):
        try:
            return cls.mod.get_password("db-explorer", cid) if cls.mod else None
        except Exception:  # noqa: BLE001
            return None

    @classmethod
    def set(cls, cid, pw):
        if not cls.mod:
            return False
        try:
            if pw is None:
                try:
                    cls.mod.delete_password("db-explorer", cid)
                except Exception:  # noqa: BLE001 - nothing stored
                    pass
            else:
                cls.mod.set_password("db-explorer", cid, pw)
            return True
        except Exception:  # noqa: BLE001
            return False


# ── Connection store ───────────────────────────────────────────────────────────────────────────────────────────────

CONN_FIELDS = {"name", "engine", "host", "port", "user", "database", "path", "uri", "options", "sslmode", "tls",
               "authSource", "profile", "region", "endpoint", "readOnly", "passwordEnv", "uriEnv", "tunnel", "color"}
TUNNEL_FIELDS = {"type", "host", "port", "user", "key", "target", "profile", "region"}


def mask_uri(u):
    return re.sub(r"(://[^:/@]+:)[^@]+@", r"\1****@", u or "")


class Store:
    """Saved connections: ~/.config/db-explorer/connections.json (mode 600). Passwords go to the OS keychain when
    the keyring package is there, otherwise into this file; --no-store keeps everything in memory."""

    def __init__(self, path, persist):
        self.path, self.persist = path, persist
        self.lock = threading.Lock()
        self.conns, self.secrets, self.session = {}, {}, {}
        if persist and os.path.exists(path):
            try:
                d = json.load(open(path, encoding="utf-8"))
                self.conns = {c["id"]: c for c in d.get("connections", []) if ID.match(str(c.get("id", "")))}
                self.secrets = {k: v for k, v in d.get("secrets", {}).items() if k in self.conns}
            except (OSError, ValueError, KeyError) as e:
                print(f"  ! {path}: {e} (starting with no saved connection)")

    def save(self):
        if not self.persist:
            return
        os.makedirs(os.path.dirname(self.path), mode=0o700, exist_ok=True)
        tmp = self.path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"connections": list(self.conns.values()), "secrets": self.secrets}, f, indent=1)
        os.replace(tmp, self.path)

    def password(self, cid):
        return self.session.get(cid) or Keyring.get(cid) or self.secrets.get(cid, {}).get("password")

    def uri(self, cid):
        return self.secrets.get(cid, {}).get("uri") or ""

    def public(self, c):
        """What the page may see of a connection: never a password, a masked URI"""
        p = {k: v for k, v in c.items() if k != "uri"}
        if c.get("uri") or self.uri(c["id"]):
            p["uri"] = mask_uri(self.uri(c["id"]))
        p["hasPassword"] = bool(self.password(c["id"]))
        p["passwordSource"] = password_source(c, self)
        return p

    def put(self, body):
        c = body.get("conn") or {}
        if not isinstance(c, dict):
            raise ValueError("conn must be an object")
        eng = ENGINES.get(str(c.get("engine", "")))
        if not eng:
            raise ValueError("unknown engine")
        with self.lock:
            cid = str(c.get("id") or "")
            if cid and not ID.match(cid):
                raise ValueError("bad id")
            cid = cid or uuid.uuid4().hex[:12]
            new = {k: c[k] for k in CONN_FIELDS if k in c and k != "uri"}
            new["id"] = cid
            new["name"] = str(new.get("name") or eng.label)[:80]
            if isinstance(new.get("tunnel"), dict):
                new["tunnel"] = {k: v for k, v in new["tunnel"].items() if k in TUNNEL_FIELDS}
            if "port" in new:
                new["port"] = int(new["port"]) if str(new["port"]).strip() else ""
            sec = dict(self.secrets.get(cid, {}))
            uri = c.get("uri")
            if isinstance(uri, str) and uri != mask_uri(sec.get("uri", "")):  # the masked URI back: keep the stored one
                sec["uri"] = uri
            if uri == "":
                sec.pop("uri", None)
            pw = body.get("password")
            if body.get("forgetPassword"):
                sec.pop("password", None)
                Keyring.set(cid, None)
                self.session.pop(cid, None)
            elif isinstance(pw, str) and pw:
                if body.get("remember"):
                    if Keyring.set(cid, pw):
                        sec.pop("password", None)
                    else:
                        sec["password"] = pw
                else:
                    self.session[cid] = pw  # this run of the bridge only
            self.conns[cid] = new
            if sec:
                self.secrets[cid] = sec
            else:
                self.secrets.pop(cid, None)
            self.save()
            return new

    def delete(self, cid):
        with self.lock:
            self.conns.pop(cid, None)
            self.secrets.pop(cid, None)
            self.session.pop(cid, None)
            Keyring.set(cid, None)
            self.save()


def password_source(c, store):
    cid = c.get("id", "")
    if store.session.get(cid):
        return "session"
    if Keyring.get(cid):
        return "keychain"
    if store.secrets.get(cid, {}).get("password"):
        return "saved"
    env = c.get("passwordEnv")
    if env and os.environ.get(env):
        return "env:" + env
    e = c.get("engine")
    if e == "postgres":
        if os.environ.get("PGPASSWORD"):
            return "env:PGPASSWORD"
        if pgpass_has(c.get("host"), c.get("port"), c.get("database"), c.get("user")):
            return "pgpass"
    if e == "mysql":
        if os.environ.get("MYSQL_PWD"):
            return "env:MYSQL_PWD"
        m = mycnf_client()
        if m and m.get("password"):
            return "mycnf"
    if e == "redis" and os.environ.get("REDISCLI_AUTH"):
        return "env:REDISCLI_AUTH"
    return ""


# ── Tunnels ────────────────────────────────────────────────────────────────────────────────────────────────────────

def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Tunnel:
    """ssh -L or aws ssm start-session port forwarding to host:port, on a free local port"""

    def __init__(self, t, host, port):
        self.proc, self.port = None, free_port()
        kind = t.get("type")
        if kind == "ssh":
            if not shutil.which("ssh"):
                raise RuntimeError("ssh is not installed")
            bastion = str(t.get("host") or "")
            if not re.fullmatch(r"[A-Za-z0-9_.:\[\]-]+", bastion):
                raise ValueError("bad SSH host")
            cmd = ["ssh", "-N", "-o", "ExitOnForwardFailure=yes", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
                   "-o", "ServerAliveInterval=30", "-L", f"127.0.0.1:{self.port}:{host}:{int(port)}"]
            if t.get("port"):
                cmd += ["-p", str(int(t["port"]))]
            if t.get("key"):
                cmd += ["-i", os.path.expanduser(str(t["key"]))]
            user = str(t.get("user") or "")
            if user and not re.fullmatch(r"[A-Za-z0-9_.-]+", user):
                raise ValueError("bad SSH user")
            cmd += ["--", f"{user}@{bastion}" if user else bastion]
        elif kind == "ssm":
            if not shutil.which("aws"):
                raise RuntimeError("the AWS CLI is not installed (aws ssm start-session)")
            if not shutil.which("session-manager-plugin"):
                raise RuntimeError("the session-manager-plugin is not installed")
            target = str(t.get("target") or "")
            if not re.fullmatch(r"(i|mi)-[0-9a-f]{8,17}", target):
                raise ValueError("SSM target must be an instance id (i-…)")
            params = json.dumps({"host": [str(host)], "portNumber": [str(int(port))], "localPortNumber": [str(self.port)]})
            cmd = ["aws", "ssm", "start-session", "--target", target, "--document-name",
                   "AWS-StartPortForwardingSessionToRemoteHost", "--parameters", params]
            if t.get("profile"):
                cmd += ["--profile", str(t["profile"])]
            if t.get("region"):
                cmd += ["--region", str(t["region"])]
        else:
            raise ValueError("tunnel type must be ssh or ssm")
        self.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        deadline = time.time() + 30
        while time.time() < deadline:
            if self.proc.poll() is not None:
                err = (self.proc.stderr.read() or b"").decode("utf-8", "replace").strip()
                raise RuntimeError(f"{kind} tunnel: {err[-400:] or 'exited'}")
            try:
                socket.create_connection(("127.0.0.1", self.port), 0.5).close()
                return
            except OSError:
                time.sleep(0.3)
        self.close()
        raise RuntimeError(f"{kind} tunnel: no answer on the local port after 30 s")

    def close(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()


# ── Engines ────────────────────────────────────────────────────────────────────────────────────────────────────────

def node(name, kind, path, leaf=False, detail="", **extra):
    return {"name": str(name), "kind": kind, "path": [str(p) for p in path], "leaf": leaf, "detail": detail, **extra}


def size(n):
    try:
        n = float(n)
    except (TypeError, ValueError):
        return ""
    for u in ("B", "KiB", "MiB", "GiB", "TiB"):
        if n < 1024 or u == "TiB":
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024


class Engine:
    id = label = ""
    kind = "sql"          # sql | document | keyvalue
    lang = "sql"          # the page's editor: sql | mongo | redis | partiql
    modules = ()          # the driver: first importable module wins
    pip = ""
    port = 0
    fields = ()           # connection form fields the page shows
    can = ()              # explain, edit, relations, native

    def driver(self):
        for m in self.modules:
            try:
                return importlib.import_module(m)
            except ImportError:
                continue
        return None

    def available(self):
        return not self.modules or self.driver() is not None

    def public(self):
        return {"id": self.id, "label": self.label, "kind": self.kind, "lang": self.lang, "port": self.port,
                "fields": list(self.fields), "can": list(self.can), "available": self.available(),
                "pip": "" if self.available() else self.pip}

    def close(self, h):
        pass

    def explain(self, h, body):
        raise ValueError(f"{self.label}: no EXPLAIN")

    def edit(self, h, body):
        raise ValueError(f"{self.label}: no row editing")

    def relations(self, h, body):
        return {"tables": [], "links": []}

    def native(self, h, body, gate):
        raise ValueError(f"{self.label}: no native request")

    def refs(self, h, body):
        raise ValueError(f"{self.label}: no references between records")


def result(columns, rows, truncated=False, ms=0, **extra):
    return {"columns": columns, "rows": [[cell(v) for v in r] for r in rows], "count": len(rows),
            "truncated": truncated, "ms": ms, **extra}


class SqlEngine(Engine):
    """Shared by the SQL engines: script splitting, read/write classification, browse and edit by primary key"""
    can = ("explain", "edit", "relations")
    ph = "%s"  # parameter placeholder

    def q(self, name):  # quote an identifier
        return '"' + str(name).replace('"', '""') + '"'

    def qual(self, ref):
        return ".".join(self.q(p) for p in (ref.get("schema"), ref["table"]) if p)

    def query(self, h, body, gate):
        text = str(body.get("text") or "")
        stmts = split_sql(text)
        if not stmts:
            raise ValueError("nothing to run")
        if len(stmts) > 50:
            raise ValueError("at most 50 statements at a time")
        kinds = [sql_kind(s) for s in stmts]
        gate(kinds, [{"kind": k, "verb": verb(s), "text": s[:2000]} for k, s in zip(kinds, stmts)])
        out = []
        for s, k in zip(stmts, kinds):
            t0 = time.time()
            try:
                r = self.run(h, body.get("db"), s, k != "read", int(body.get("limit") or ARGS.max_rows))
            except Exception as e:  # noqa: BLE001 - report which statement failed, keep the earlier results
                out.append({"error": scrub(str(e)), "statement": s[:300], "kind": k})
                break
            r.update(statement=s[:300], kind=k, ms=int((time.time() - t0) * 1000))
            if k != "read":
                print(f"{now()} write [{h['name']}] {verb(s)} → {r.get('affected', '?')} row(s)")
            out.append(r)
        return {"results": out}

    # ── Foreign keys: browse a filtered table, follow a value, list the rows pointing to a row ──

    def lit(self, h, v, typ):
        return sql_lit(v)

    def cols_of(self, h, ref):
        return self.columns(h, ref)[-2]

    def where_sql(self, h, cols, where):
        if not where:
            return ""
        if not isinstance(where, dict) or len(where) > 16:
            raise ValueError("where must be an object of column: value")
        types = {c["name"]: c["type"] for c in cols}
        parts = []
        for k, v in where.items():
            if k not in types:
                raise ValueError(f"no column {k}")
            parts.append(f"{self.q(k)} IS NULL" if v is None else f"{self.q(k)} = {self.lit(h, v, types[k])}")
        return " WHERE " + " AND ".join(parts)

    def fks_out(self, h, ref):
        """[{name, cols, label, ref, refCols}]: this table's foreign keys (cols here → refCols of ref)"""
        return []

    def fks_in(self, h, ref):
        """[{name, cols, label, ref, refCols}]: the foreign keys pointing to this table (cols of ref → refCols here)"""
        return []

    def refs(self, h, body):
        ref, row = body["ref"], body.get("row") or {}
        if not isinstance(row, dict):
            raise ValueError("row must be an object")
        out = []
        for f in self.fks_in(h, ref)[:60]:
            if any(c not in row for c in f["refCols"]):
                continue
            g = dict(f, count=None)
            try:
                w = self.where_sql(h, self.cols_of(h, f["ref"]), {c: row[rc] for c, rc in zip(f["cols"], f["refCols"])})
                g["count"] = int(self.rows(h, f["ref"].get("db"), f"SELECT count(*) FROM {self.qual(f['ref'])}{w}")[0][0])
            except Exception as e:  # noqa: BLE001 - one table not readable: say so, keep the others
                g["error"] = scrub(str(e))
            out.append(g)
        return {"refs": out}

    def nav(self, h, ref, kind_ok):
        """What a browse result adds for navigation"""
        return {"fks": self.fks_out(h, ref) if kind_ok else [], "refs": kind_ok}


def limit_of(body):
    return max(1, min(int(body.get("limit") or 200), ARGS.max_rows))


def sql_lit(v):
    """A standard SQL literal for a value from the page (a filter on a browsed table): numbers as they are, text quoted"""
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, (int, float)) and math.isfinite(v):
        return repr(v)
    if isinstance(v, (dict, list)):
        v = json.dumps(v)
    s = str(v)
    if "\x00" in s or len(s) > 10000:
        raise ValueError("bad filter value")
    return "'" + s.replace("'", "''") + "'"


def pg_base(t):
    """A PostgreSQL type without its modifier: an explicit cast to char(2) or numeric(5,2) would silently truncate or
    round, while the assignment to the column refuses a value that does not fit ("character" alone means char(1))"""
    t = re.sub(r"\(\d+(,\d+)?\)", "", t)
    return re.sub(r"^(character|bit)(?=$|\[)", lambda m: {"character": "bpchar", "bit": "varbit"}[m.group(1)], t)


# ─ PostgreSQL ─

class Postgres(SqlEngine):
    id, label, port = "postgres", "PostgreSQL", 5432
    modules, pip = ("psycopg", "psycopg2"), '"psycopg[binary]"'
    fields = ("host", "port", "user", "password", "database", "sslmode", "tunnel")

    def open(self, c, host, port, password):
        h = {"cfg": c, "host": host, "port": port, "password": password, "conns": {}, "name": c["name"],
             "db": c.get("database") or "postgres"}
        conn = self.conn(h, h["db"])
        h["version"] = self._one(conn, "SHOW server_version")
        return h

    def conn(self, h, db):
        db = db or h["db"]
        c = h["conns"].get(db)
        if c is not None and not c.closed:
            return c
        d = self.driver()
        kw = dict(host=h["host"], port=h["port"], user=h["cfg"].get("user") or None, dbname=db, connect_timeout=10,
                  application_name="db-explorer", options=f"-c statement_timeout={ARGS.timeout * 1000}")
        if h["password"]:
            kw["password"] = h["password"]
        if h["cfg"].get("sslmode"):
            kw["sslmode"] = h["cfg"]["sslmode"]
        c = d.connect(**kw)
        c.autocommit = False
        if d.__name__ == "psycopg":
            c.read_only = True
        else:
            c.set_session(readonly=True)
        h["conns"][db] = c
        return c

    def set_ro(self, c, ro):
        if hasattr(c, "read_only"):
            c.read_only = ro
        else:
            c.set_session(readonly=ro)

    def _one(self, conn, sql, params=None):
        with conn.cursor() as cur:
            cur.execute(sql, params)
            v = cur.fetchone()[0]
        conn.rollback()
        return v

    def rows(self, h, db, sql, params=None):
        c = self.conn(h, db)
        try:
            with c.cursor() as cur:
                cur.execute(sql, params)
                return cur.fetchall()
        finally:
            c.rollback()

    def run(self, h, db, sql, write, limit):
        c = self.conn(h, db)
        self.set_ro(c, not write)
        w = sql_words(sql)
        named = not write and w and w[0] in ("SELECT", "WITH", "VALUES", "TABLE")
        try:
            with (c.cursor(name="dbx_" + secrets.token_hex(4)) if named else c.cursor()) as cur:
                cur.execute(sql)
                if named:
                    rows = cur.fetchmany(limit + 1)
                if cur.description is None:
                    n = cur.rowcount
                    msg = getattr(cur, "statusmessage", "") or ""
                    c.commit() if write else c.rollback()
                    return result([], [], affected=n, message=msg)
                if not named:
                    rows = cur.fetchmany(limit + 1)
                cols = [{"name": d.name if hasattr(d, "name") else d[0], "type": self.typename(c, d)} for d in cur.description]
                n = cur.rowcount
            c.commit() if write else c.rollback()
            return result(cols, rows[:limit], len(rows) > limit, affected=n if write else None)
        except Exception:
            c.rollback()
            raise
        finally:
            self.set_ro(c, True)

    TYPES = {16: "bool", 20: "int8", 21: "int2", 23: "int4", 25: "text", 114: "json", 700: "float4", 701: "float8",
             1043: "varchar", 1082: "date", 1114: "timestamp", 1184: "timestamptz", 1700: "numeric", 2950: "uuid",
             3802: "jsonb", 17: "bytea", 1042: "char", 1083: "time", 26: "oid", 19: "name"}

    def typename(self, c, d):
        oid = getattr(d, "type_code", None)
        return self.TYPES.get(oid, str(oid))

    def oid(self, h, ref):
        r = self.rows(h, ref.get("db"), "SELECT c.oid, c.relkind FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                      "WHERE n.nspname = %s AND c.relname = %s", (ref.get("schema") or "public", ref["table"]))
        if not r:
            raise ValueError(f"no table {ref.get('schema')}.{ref['table']}")
        return r[0]

    def columns(self, h, ref):
        oid, kind = self.oid(h, ref)
        cols = self.rows(h, ref.get("db"), "SELECT a.attname, format_type(a.atttypid, a.atttypmod), NOT a.attnotnull, "
                         "pg_get_expr(d.adbin, d.adrelid) FROM pg_attribute a LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid "
                         "AND d.adnum = a.attnum WHERE a.attrelid = %s AND a.attnum > 0 AND NOT a.attisdropped ORDER BY a.attnum", (oid,))
        pk = [r[0] for r in self.rows(h, ref.get("db"), "SELECT a.attname FROM pg_index i JOIN pg_attribute a ON a.attrelid = i.indrelid "
                                      "AND a.attnum = ANY(i.indkey) WHERE i.indrelid = %s AND i.indisprimary "
                                      "ORDER BY array_position(i.indkey, a.attnum)", (oid,))]
        return oid, kind, [{"name": r[0], "type": r[1], "nullable": r[2], "default": r[3], "pk": r[0] in pk} for r in cols], pk

    def tree(self, h, path):
        if not path:
            dbs = self.rows(h, None, "SELECT datname, pg_database_size(datname) FROM pg_database WHERE NOT datistemplate "
                            "AND datallowconn AND has_database_privilege(datname, 'CONNECT') ORDER BY 1")
            return [node(d, "database", [d], detail=size(s)) for d, s in dbs]
        db = path[0]
        if len(path) == 1:
            return [node(s, "schema", [db, s]) for (s,) in self.rows(
                h, db, "SELECT nspname FROM pg_namespace WHERE nspname !~ '^pg_' AND nspname <> 'information_schema' ORDER BY 1")]
        if len(path) == 2:
            kinds = {"r": "table", "p": "table", "v": "view", "m": "view", "f": "table"}
            rows = self.rows(h, db, "SELECT c.relname, c.relkind, c.reltuples::bigint, pg_total_relation_size(c.oid) FROM pg_class c "
                             "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = %s AND c.relkind IN ('r','p','v','m','f') "
                             "AND NOT c.relispartition ORDER BY 1", (path[1],))
            return [node(t, kinds[k], [db, path[1], t], detail=" · ".join(x for x in (f"~{n} rows" if n >= 0 and k in "rpm" else "", size(s) if k in "rpm" else k == "v" and "view" or "") if x),
                         ref={"db": db, "schema": path[1], "table": t}) for t, k, n, s in rows]
        ref = {"db": db, "schema": path[1], "table": path[2]}
        oid, _, cols, pk = self.columns(h, ref)
        out = [node(c["name"], "column", path + [c["name"]], True, c["type"] + ("" if c["nullable"] else " not null"),
                    pk=c["pk"]) for c in cols]
        for name, df, uniq in self.rows(h, db, "SELECT i.relname, pg_get_indexdef(x.indexrelid), x.indisunique FROM pg_index x "
                                        "JOIN pg_class i ON i.oid = x.indexrelid WHERE x.indrelid = %s ORDER BY 1", (oid,)):
            out.append(node(name, "index", path + ["#" + name], True, re.sub(r"^.*? USING ", "", df), unique=uniq))
        for name, df in self.rows(h, db, "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid = %s AND contype = 'f' ORDER BY 1", (oid,)):
            out.append(node(name, "fk", path + ["→" + name], True, df))
        return out

    def browse(self, h, body):
        ref = body["ref"]
        _, kind, cols, pk = self.columns(h, ref)
        lim, off = limit_of(body), max(0, int(body.get("offset") or 0))
        order = " ORDER BY " + ", ".join(self.q(p) for p in pk) if pk else ""
        w = self.where_sql(h, cols, body.get("where"))
        r = self.run(h, ref.get("db"), f"SELECT * FROM {self.qual(ref)}{w}{order} LIMIT {lim} OFFSET {off}", False, lim)
        r["columns"] = [{"name": c["name"], "type": c["type"], "pk": c["pk"]} for c in cols]
        r.update(pk=pk, editable=bool(pk) and kind in ("r", "p"), offset=off, **self.nav(h, ref, kind in ("r", "p")))
        return r

    def lit(self, h, v, typ):
        if v is None:
            return "NULL"
        return sql_lit(str(v).lower() if isinstance(v, bool) else v) + "::" + pg_base(typ)

    FK_SQL = """
        SELECT c.conname, n.nspname, t.relname,
          ARRAY(SELECT a.attname::text FROM unnest(c.conkey) WITH ORDINALITY k(att, i) JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.att ORDER BY k.i),
          ARRAY(SELECT a.attname::text FROM unnest(c.confkey) WITH ORDINALITY k(att, i) JOIN pg_attribute a ON a.attrelid = c.confrelid AND a.attnum = k.att ORDER BY k.i)
        FROM pg_constraint c JOIN pg_class t ON t.oid = c.{other} JOIN pg_namespace n ON n.oid = t.relnamespace
        WHERE c.contype = 'f' AND c.{this} = %s ORDER BY 1"""

    def fk_list(self, h, ref, incoming):
        """conkey: columns of the referencing table, confkey: those of the referenced one"""
        oid, _ = self.oid(h, ref)
        sch = ref.get("schema") or "public"
        sql = self.FK_SQL.format(this="confrelid" if incoming else "conrelid", other="conrelid" if incoming else "confrelid")
        return [{"name": name, "cols": list(conkey), "refCols": list(confkey),
                 "label": rel if nsp == sch else f"{nsp}.{rel}", "ref": {"db": ref.get("db"), "schema": nsp, "table": rel}}
                for name, nsp, rel, conkey, confkey in self.rows(h, ref.get("db"), sql, (oid,))]

    def fks_out(self, h, ref):
        return self.fk_list(h, ref, False)

    def fks_in(self, h, ref):
        return self.fk_list(h, ref, True)

    def explain(self, h, body):
        text = split_sql(str(body.get("text") or ""))
        if len(text) != 1:
            raise ValueError("EXPLAIN takes one statement")
        s = text[0]
        analyze = bool(body.get("analyze"))
        if analyze and sql_kind(s) != "read":
            raise Denied("EXPLAIN ANALYZE runs the statement: only for reads")
        c = self.conn(h, body.get("db"))
        try:
            with c.cursor() as cur:
                cur.execute(f"EXPLAIN (FORMAT JSON{', ANALYZE, BUFFERS' if analyze else ''}) {s}")
                plan = cur.fetchone()[0]
                cur.execute(f"EXPLAIN ({'ANALYZE, BUFFERS' if analyze else 'COSTS'}) {s}")
                txt = "\n".join(r[0] for r in cur.fetchall())
        finally:
            c.rollback()
        return {"text": txt, "plan": cell(plan if not isinstance(plan, str) else json.loads(plan))}

    def edit(self, h, body):
        ref = body["ref"]
        _, kind, cols, pk = self.columns(h, ref)
        if not pk:
            raise ValueError("no primary key: rows of this table cannot be edited one by one")
        types = {c["name"]: pg_base(c["type"]) for c in cols}
        op, key, vals = body.get("op"), body.get("key") or {}, body.get("values") or {}
        for k in list(key) + list(vals):
            if k not in types:
                raise ValueError(f"no column {k}")
        if op != "insert" and set(key) != set(pk):
            raise ValueError("the key must give every primary key column")
        ph = lambda col: f"%s::{types[col]}"  # noqa: E731 - text from the page, cast by the column's own type
        where = " AND ".join(f"{self.q(k)} = {ph(k)}" for k in pk)
        if op == "update":
            if not vals:
                raise ValueError("nothing to change")
            sql = f"UPDATE {self.qual(ref)} SET " + ", ".join(f"{self.q(k)} = {ph(k)}" for k in vals) + f" WHERE {where}"
            params = [vals[k] for k in vals] + [key[k] for k in pk]
        elif op == "delete":
            sql, params = f"DELETE FROM {self.qual(ref)} WHERE {where}", [key[k] for k in pk]
        elif op == "insert":
            if not vals:
                sql, params = f"INSERT INTO {self.qual(ref)} DEFAULT VALUES", []
            else:
                sql = f"INSERT INTO {self.qual(ref)} (" + ", ".join(self.q(k) for k in vals) + ") VALUES (" + ", ".join(ph(k) for k in vals) + ")"
                params = list(vals.values())
        else:
            raise ValueError("op must be update, insert or delete")
        c = self.conn(h, ref.get("db"))
        self.set_ro(c, False)
        try:
            with c.cursor() as cur:
                cur.execute(sql, params)
                n = cur.rowcount
            if op != "insert" and n != 1:
                c.rollback()
                raise ValueError(f"{n} rows matched instead of 1: nothing changed")
            c.commit()
        except Exception:
            c.rollback()
            raise
        finally:
            self.set_ro(c, True)
        return {"affected": n, "sql": sql}

    def relations(self, h, body):
        db, schema = body.get("db"), body.get("schema") or "public"
        tr = self.rows(h, db, "SELECT c.relname, c.reltuples::bigint FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                       "WHERE n.nspname = %s AND c.relkind IN ('r','p') AND NOT c.relispartition ORDER BY 1", (schema,))
        tables = [r[0] for r in tr]
        links = self.rows(h, db, """
            SELECT cn.nspname, cl.relname, fn.nspname, fl.relname, c.conname,
              (SELECT string_agg(a.attname, ', ' ORDER BY k.n) FROM unnest(c.conkey) WITH ORDINALITY k(att, n)
                 JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.att),
              (SELECT string_agg(a.attname, ', ' ORDER BY k.n) FROM unnest(c.confkey) WITH ORDINALITY k(att, n)
                 JOIN pg_attribute a ON a.attrelid = c.confrelid AND a.attnum = k.att)
            FROM pg_constraint c JOIN pg_class cl ON cl.oid = c.conrelid JOIN pg_namespace cn ON cn.oid = cl.relnamespace
            JOIN pg_class fl ON fl.oid = c.confrelid JOIN pg_namespace fn ON fn.oid = fl.relnamespace
            WHERE c.contype = 'f' AND (cn.nspname = %s OR fn.nspname = %s) ORDER BY 2, 5""", (schema, schema))
        nm = lambda s, t: t if s == schema else f"{s}.{t}"  # noqa: E731
        return {"tables": tables, "rows": {t: int(n) for t, n in tr if n is not None and n >= 0},
                "links": [{"from": nm(a, b), "to": nm(c, d), "name": n, "cols": fc, "refCols": tc} for a, b, c, d, n, fc, tc in links]}

    def close(self, h):
        for c in h["conns"].values():
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass


# ─ MySQL / MariaDB ─

class Mysql(SqlEngine):
    id, label, port = "mysql", "MySQL / MariaDB", 3306
    modules, pip = ("pymysql",), "pymysql"
    fields = ("host", "port", "user", "password", "database", "tls", "tunnel")

    def q(self, name):
        return "`" + str(name).replace("`", "``") + "`"

    def qual(self, ref):
        return ".".join(self.q(p) for p in (ref.get("db"), ref["table"]) if p)

    def open(self, c, host, port, password):
        d = self.driver()
        kw = dict(host=host, port=port, user=c.get("user") or None, database=c.get("database") or None, connect_timeout=10,
                  read_timeout=ARGS.timeout + 5, write_timeout=ARGS.timeout + 5, charset="utf8mb4", autocommit=True)
        if password is not None:
            kw["password"] = password
        elif os.path.exists(os.path.expanduser("~/.my.cnf")):
            kw["read_default_file"] = os.path.expanduser("~/.my.cnf")
            for k in ("host", "port", "user"):  # the page's values win over the file's
                if kw.get(k) is None:
                    kw.pop(k)
        if c.get("tls"):
            kw["ssl"] = {"check_hostname": True}
        h = {"cfg": c, "kw": kw, "name": c["name"]}
        self.init(h)
        return h

    def init(self, h):
        """(Re)opens the connection: read-only session, statement timeout"""
        conn = h["conn"] = self.driver().connect(**h["kw"])
        with conn.cursor() as cur:
            cur.execute("SELECT VERSION()")
            h["version"] = cur.fetchone()[0]
            h["maria"] = "mariadb" in h["version"].lower()
            for s in (f"SET SESSION MAX_EXECUTION_TIME = {ARGS.timeout * 1000}", f"SET SESSION max_statement_time = {ARGS.timeout}"):
                try:
                    cur.execute(s)
                except Exception:  # noqa: BLE001 - the other server's variable
                    pass
            cur.execute("SET SESSION TRANSACTION READ ONLY")

    def live(self, h):
        try:
            h["conn"].ping(False)
        except Exception:  # noqa: BLE001 - gone (server restart, wait_timeout): a new one
            try:
                h["conn"].close()
            except Exception:  # noqa: BLE001
                pass
            self.init(h)
        return h["conn"]

    def rows(self, h, db, sql, params=None):
        c = self.live(h)
        with c.cursor() as cur:
            if db:
                c.select_db(db)
            cur.execute(sql, params)
            return cur.fetchall()

    def run(self, h, db, sql, write, limit):
        d = self.driver()
        c = self.live(h)
        if db:
            c.select_db(db)
        if write:
            with c.cursor() as cur:
                cur.execute("SET SESSION TRANSACTION READ WRITE")
        try:
            cur = c.cursor(d.cursors.SSCursor)
            try:
                cur.execute(sql)
                if cur.description is None:
                    return result([], [], affected=cur.rowcount)
                rows = cur.fetchmany(limit + 1)
                cols = [{"name": x[0], "type": self.typename(x[1])} for x in cur.description]
                return result(cols, rows[:limit], len(rows) > limit)
            finally:
                cur.close()
        finally:
            if write:
                with c.cursor() as cur:
                    cur.execute("SET SESSION TRANSACTION READ ONLY")

    def typename(self, code):
        try:
            from pymysql.constants import FIELD_TYPE
            names = {v: k.lower() for k, v in vars(FIELD_TYPE).items() if k.isupper()}
            return names.get(code, str(code))
        except ImportError:
            return str(code)

    def columns(self, h, ref):
        t = self.rows(h, None, "SELECT TABLE_TYPE FROM information_schema.TABLES WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s", (ref["db"], ref["table"]))
        if not t:
            raise ValueError(f"no table {ref['db']}.{ref['table']}")
        cols = self.rows(h, None, "SELECT COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE, COLUMN_DEFAULT, COLUMN_KEY, EXTRA FROM information_schema.COLUMNS "
                         "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s ORDER BY ORDINAL_POSITION", (ref["db"], ref["table"]))
        pk = [r[0] for r in self.rows(h, None, "SELECT COLUMN_NAME FROM information_schema.KEY_COLUMN_USAGE WHERE TABLE_SCHEMA = %s "
                                      "AND TABLE_NAME = %s AND CONSTRAINT_NAME = 'PRIMARY' ORDER BY ORDINAL_POSITION", (ref["db"], ref["table"]))]
        return t[0][0], [{"name": r[0], "type": r[1], "nullable": r[2] == "YES", "default": r[3], "pk": r[0] in pk,
                          "extra": r[5]} for r in cols], pk

    def tree(self, h, path):
        if not path:
            return [node(d, "database", [d]) for (d,) in self.rows(h, None, "SHOW DATABASES")]
        db = path[0]
        if len(path) == 1:
            rows = self.rows(h, None, "SELECT TABLE_NAME, TABLE_TYPE, TABLE_ROWS, DATA_LENGTH + INDEX_LENGTH FROM information_schema.TABLES "
                             "WHERE TABLE_SCHEMA = %s ORDER BY 1", (db,))
            return [node(t, "view" if "VIEW" in k else "table", [db, t],
                         detail=" · ".join(x for x in (f"~{n} rows" if n is not None else "", size(s) if s else "") if x),
                         ref={"db": db, "table": t}) for t, k, n, s in rows]
        ref = {"db": db, "table": path[1]}
        _, cols, pk = self.columns(h, ref)
        out = [node(c["name"], "column", path + [c["name"]], True, c["type"] + ("" if c["nullable"] else " not null") +
                    (" " + c["extra"] if c["extra"] else ""), pk=c["pk"]) for c in cols]
        for name, nonuniq, cs in self.rows(h, None, "SELECT INDEX_NAME, MIN(NON_UNIQUE), GROUP_CONCAT(COLUMN_NAME ORDER BY SEQ_IN_INDEX SEPARATOR ', ') "
                                           "FROM information_schema.STATISTICS WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s GROUP BY INDEX_NAME ORDER BY 1", (db, path[1])):
            out.append(node(name, "index", path + ["#" + name], True, f"({cs})", unique=not int(nonuniq)))
        for lk in self.fks(h, db, path[1]):
            out.append(node(lk["name"], "fk", path + ["→" + lk["name"]], True, f"({lk['cols']}) → {lk['to']} ({lk['refCols']})"))
        return out

    def fks(self, h, db, table=None):
        rows = self.rows(h, None, "SELECT CONSTRAINT_NAME, TABLE_NAME, GROUP_CONCAT(COLUMN_NAME ORDER BY ORDINAL_POSITION SEPARATOR ', '), "
                         "REFERENCED_TABLE_SCHEMA, REFERENCED_TABLE_NAME, GROUP_CONCAT(REFERENCED_COLUMN_NAME ORDER BY ORDINAL_POSITION SEPARATOR ', ') "
                         "FROM information_schema.KEY_COLUMN_USAGE WHERE TABLE_SCHEMA = %s AND REFERENCED_TABLE_NAME IS NOT NULL"
                         + (" AND TABLE_NAME = %s" if table else "") + " GROUP BY CONSTRAINT_NAME, TABLE_NAME, REFERENCED_TABLE_SCHEMA, REFERENCED_TABLE_NAME ORDER BY 2, 1",
                         (db, table) if table else (db,))
        return [{"name": n, "from": t, "cols": c, "to": rt if rs == db else f"{rs}.{rt}", "refCols": rc} for n, t, c, rs, rt, rc in rows]

    def browse(self, h, body):
        ref = body["ref"]
        kind, cols, pk = self.columns(h, ref)
        lim, off = limit_of(body), max(0, int(body.get("offset") or 0))
        order = " ORDER BY " + ", ".join(self.q(p) for p in pk) if pk else ""
        w = self.where_sql(h, cols, body.get("where"))
        r = self.run(h, None, f"SELECT * FROM {self.qual(ref)}{w}{order} LIMIT {lim} OFFSET {off}", False, lim)
        r["columns"] = [{"name": c["name"], "type": c["type"], "pk": c["pk"]} for c in cols]
        r.update(pk=pk, editable=bool(pk) and kind == "BASE TABLE", offset=off, **self.nav(h, ref, kind == "BASE TABLE"))
        return r

    def lit(self, h, v, typ):
        if v is None:
            return "NULL"
        if isinstance(v, bool):
            v = int(v)
        if isinstance(v, (dict, list)):
            v = json.dumps(v)
        if isinstance(v, float) and not math.isfinite(v):
            raise ValueError("bad filter value")
        return self.live(h).escape(v)  # quotes and escapes backslashes too (sql_mode without NO_BACKSLASH_ESCAPES)

    def fk_rows(self, h, db, table, incoming):
        sep = "'\x1f'"  # SEPARATOR takes a literal: a control character no column name has
        return self.rows(h, None, "SELECT CONSTRAINT_NAME, TABLE_SCHEMA, TABLE_NAME, REFERENCED_TABLE_SCHEMA, REFERENCED_TABLE_NAME, "
                         f"GROUP_CONCAT(COLUMN_NAME ORDER BY ORDINAL_POSITION SEPARATOR {sep}), "
                         f"GROUP_CONCAT(REFERENCED_COLUMN_NAME ORDER BY ORDINAL_POSITION SEPARATOR {sep}) "
                         "FROM information_schema.KEY_COLUMN_USAGE WHERE REFERENCED_TABLE_NAME IS NOT NULL AND "
                         + ("REFERENCED_TABLE_SCHEMA = %s AND REFERENCED_TABLE_NAME = %s" if incoming else "TABLE_SCHEMA = %s AND TABLE_NAME = %s")
                         + " GROUP BY 1, 2, 3, 4, 5 ORDER BY 3, 1", (db, table))

    def fks_out(self, h, ref):
        return [{"name": n, "cols": c.split("\x1f"), "refCols": rc.split("\x1f"), "label": rt if rs == ref["db"] else f"{rs}.{rt}",
                 "ref": {"db": rs, "table": rt}} for n, _, _, rs, rt, c, rc in self.fk_rows(h, ref["db"], ref["table"], False)]

    def fks_in(self, h, ref):
        return [{"name": n, "cols": c.split("\x1f"), "refCols": rc.split("\x1f"), "label": t if s_ == ref["db"] else f"{s_}.{t}",
                 "ref": {"db": s_, "table": t}} for n, s_, t, _, _, c, rc in self.fk_rows(h, ref["db"], ref["table"], True)]

    def explain(self, h, body):
        text = split_sql(str(body.get("text") or ""))
        if len(text) != 1:
            raise ValueError("EXPLAIN takes one statement")
        s = text[0]
        analyze = bool(body.get("analyze"))
        if analyze and sql_kind(s) != "read":
            raise Denied("EXPLAIN ANALYZE runs the statement: only for reads")
        db = body.get("db")
        tries = (["ANALYZE FORMAT=JSON " if h["maria"] else "EXPLAIN ANALYZE "] if analyze else
                 (["EXPLAIN FORMAT=JSON "] if h["maria"] else ["EXPLAIN FORMAT=TREE ", "EXPLAIN "]))
        err = None
        for pre in tries:
            try:
                rows = self.rows(h, db, pre + s)
                txt = "\n".join(str(r[0]) for r in rows) if len(rows[0]) == 1 else None
                tab = self.run(h, db, "EXPLAIN " + s, False, 200) if txt is None or pre.startswith("EXPLAIN FORMAT=TREE") else None
                return {"text": txt or "", "table": tab}
            except Exception as e:  # noqa: BLE001 - older server: the next form
                err = e
        raise err

    def edit(self, h, body):
        ref = body["ref"]
        _, cols, pk = self.columns(h, ref)
        if not pk:
            raise ValueError("no primary key: rows of this table cannot be edited one by one")
        names = {c["name"] for c in cols}
        op, key, vals = body.get("op"), body.get("key") or {}, body.get("values") or {}
        for k in list(key) + list(vals):
            if k not in names:
                raise ValueError(f"no column {k}")
        if op != "insert" and set(key) != set(pk):
            raise ValueError("the key must give every primary key column")
        where = " AND ".join(f"{self.q(k)} = %s" for k in pk)
        if op == "update":
            sql, params = f"UPDATE {self.qual(ref)} SET " + ", ".join(f"{self.q(k)} = %s" for k in vals) + f" WHERE {where} LIMIT 2", list(vals.values()) + [key[k] for k in pk]
        elif op == "delete":
            sql, params = f"DELETE FROM {self.qual(ref)} WHERE {where} LIMIT 2", [key[k] for k in pk]
        elif op == "insert":
            sql = f"INSERT INTO {self.qual(ref)} (" + ", ".join(self.q(k) for k in vals) + ") VALUES (" + ", ".join("%s" for _ in vals) + ")"
            params = list(vals.values())
        else:
            raise ValueError("op must be update, insert or delete")
        c = self.live(h)
        with c.cursor() as cur:
            cur.execute("SET SESSION TRANSACTION READ WRITE")
            try:
                cur.execute("START TRANSACTION")
                n = cur.execute(sql, params)
                if op != "insert" and n > 1:
                    cur.execute("ROLLBACK")
                    raise ValueError(f"{n} rows matched instead of 1: nothing changed")
                cur.execute("COMMIT")
            except Exception:
                cur.execute("ROLLBACK")
                raise
            finally:
                cur.execute("SET SESSION TRANSACTION READ ONLY")
        return {"affected": n, "sql": sql}

    def relations(self, h, body):
        db = body.get("db") or h["cfg"].get("database")
        if not db:
            raise ValueError("choose a database")
        tr = self.rows(h, None, "SELECT TABLE_NAME, TABLE_ROWS FROM information_schema.TABLES WHERE TABLE_SCHEMA = %s AND TABLE_TYPE = 'BASE TABLE' ORDER BY 1", (db,))
        return {"tables": [t for t, _ in tr], "rows": {t: int(n) for t, n in tr if n is not None}, "links": self.fks(h, db)}

    def close(self, h):
        try:
            h["conn"].close()
        except Exception:  # noqa: BLE001
            pass


# ─ SQLite ─

class Sqlite(SqlEngine):
    id, label, port = "sqlite", "SQLite", 0
    modules, pip = ("sqlite3",), ""
    fields = ("path",)
    ph = "?"

    def open(self, c, host, port, password):
        import sqlite3
        path = os.path.expanduser(str(c.get("path") or ""))
        if not os.path.isfile(path):
            raise ValueError(f"no such file: {path}")
        ro = sqlite3.connect(f"file:{quote(os.path.abspath(path))}?mode=ro", uri=True, check_same_thread=False, timeout=5)
        h = {"cfg": c, "conn": ro, "path": path, "rw": None, "name": c["name"], "version": "SQLite " + sqlite3.sqlite_version}
        ro.execute("SELECT count(*) FROM sqlite_master").fetchone()  # not a database: fails here
        return h

    def rw(self, h):
        import sqlite3
        if h["rw"] is None:
            h["rw"] = sqlite3.connect(h["path"], check_same_thread=False, timeout=5)
        return h["rw"]

    def rows(self, h, db, sql, params=()):
        return h["conn"].execute(sql, params).fetchall()

    def run(self, h, db, sql, write, limit):
        c = self.rw(h) if write else h["conn"]
        deadline = time.time() + ARGS.timeout
        c.set_progress_handler(lambda: 1 if time.time() > deadline else 0, 10000)
        try:
            cur = c.execute(sql)
            if cur.description is None:
                n = cur.rowcount
                if write:
                    c.commit()
                return result([], [], affected=n)
            rows = cur.fetchmany(limit + 1)
            return result([{"name": d[0], "type": ""} for d in cur.description], rows[:limit], len(rows) > limit)
        except Exception:
            if write:
                c.rollback()
            raise
        finally:
            c.set_progress_handler(None, 0)

    def columns(self, h, ref):
        t = self.rows(h, None, "SELECT type FROM sqlite_master WHERE name = ? AND type IN ('table', 'view')", (ref["table"],))
        if not t:
            raise ValueError(f"no table {ref['table']}")
        info = self.rows(h, None, f"PRAGMA table_info({self.q(ref['table'])})")
        pk = [r[1] for r in sorted((r for r in info if r[5]), key=lambda r: r[5])]
        return t[0][0], [{"name": r[1], "type": r[2], "nullable": not r[3], "default": r[4], "pk": bool(r[5])} for r in info], pk

    def tree(self, h, path):
        if not path:
            rows = self.rows(h, None, "SELECT name, type FROM sqlite_master WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%' ORDER BY 1")
            return [node(n, t, [n], ref={"db": "main", "table": n}) for n, t in rows]
        ref = {"table": path[0]}
        _, cols, pk = self.columns(h, ref)
        out = [node(c["name"], "column", path + [c["name"]], True, (c["type"] or "any") + ("" if c["nullable"] else " not null"), pk=c["pk"]) for c in cols]
        for r in self.rows(h, None, f"PRAGMA index_list({self.q(path[0])})"):
            cs = ", ".join(x[2] or "?" for x in self.rows(h, None, f"PRAGMA index_info({self.q(r[1])})"))
            out.append(node(r[1], "index", path + ["#" + r[1]], True, f"({cs})", unique=bool(r[2])))
        for lk in self.fks(h, path[0]):
            out.append(node(lk["name"], "fk", path + ["→" + lk["name"]], True, f"({lk['cols']}) → {lk['to']} ({lk['refCols']})"))
        return out

    def fks(self, h, table):
        groups = {}
        for r in self.rows(h, None, f"PRAGMA foreign_key_list({self.q(table)})"):
            g = groups.setdefault(r[0], {"name": f"fk_{table}_{r[0]}", "from": table, "to": r[2], "c": [], "rc": []})
            g["c"].append(r[3])
            g["rc"].append(r[4] or "?")
        return [{"name": g["name"], "from": g["from"], "to": g["to"], "cols": ", ".join(g["c"]), "refCols": ", ".join(g["rc"])} for g in groups.values()]

    def browse(self, h, body):
        ref = body["ref"]
        kind, cols, pk = self.columns(h, ref)
        lim, off = limit_of(body), max(0, int(body.get("offset") or 0))
        order = " ORDER BY " + ", ".join(self.q(p) for p in pk) if pk else ""
        w = self.where_sql(h, cols, body.get("where"))
        r = self.run(h, None, f"SELECT * FROM {self.q(ref['table'])}{w}{order} LIMIT {lim} OFFSET {off}", False, lim)
        r["columns"] = [{"name": c["name"], "type": c["type"], "pk": c["pk"]} for c in cols]
        r.update(pk=pk, editable=bool(pk) and kind == "table", offset=off, **self.nav(h, ref, kind == "table"))
        return r

    def fk_groups(self, h, table):
        groups = {}
        for r in self.rows(h, None, f"PRAGMA foreign_key_list({self.q(table)})"):
            g = groups.setdefault(r[0], {"name": f"fk_{table}_{r[0]}", "to": r[2], "cols": [], "refCols": []})
            g["cols"].append(r[3])
            g["refCols"].append(r[4])
        for g in groups.values():
            if None in g["refCols"]:  # REFERENCES t without columns: its primary key
                g["refCols"] = self.columns(h, {"table": g["to"]})[2]
        return list(groups.values())

    def fks_out(self, h, ref):
        return [{"name": g["name"], "cols": g["cols"], "refCols": g["refCols"], "label": g["to"], "ref": {"db": "main", "table": g["to"]}}
                for g in self.fk_groups(h, ref["table"])]

    def fks_in(self, h, ref):
        out = []
        for (t,) in self.rows(h, None, "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY 1"):
            out += [{"name": g["name"], "cols": g["cols"], "refCols": g["refCols"], "label": t, "ref": {"db": "main", "table": t}}
                    for g in self.fk_groups(h, t) if g["to"].lower() == ref["table"].lower()]
        return out

    def explain(self, h, body):
        text = split_sql(str(body.get("text") or ""))
        if len(text) != 1:
            raise ValueError("EXPLAIN takes one statement")
        rows = self.rows(h, None, "EXPLAIN QUERY PLAN " + text[0])
        depth, lines = {0: 0}, []
        for i, parent, _, detail in rows:
            depth[i] = depth.get(parent, 0) + 1
            lines.append("  " * (depth[i] - 1) + "→ " + detail)
        return {"text": "\n".join(lines)}

    def edit(self, h, body):
        ref = body["ref"]
        _, cols, pk = self.columns(h, ref)
        if not pk:
            raise ValueError("no primary key: rows of this table cannot be edited one by one")
        names = {c["name"] for c in cols}
        op, key, vals = body.get("op"), body.get("key") or {}, body.get("values") or {}
        for k in list(key) + list(vals):
            if k not in names:
                raise ValueError(f"no column {k}")
        if op != "insert" and set(key) != set(pk):
            raise ValueError("the key must give every primary key column")
        t = self.q(ref["table"])
        where = " AND ".join(f"{self.q(k)} = ?" for k in pk)
        if op == "update":
            sql, params = f"UPDATE {t} SET " + ", ".join(f"{self.q(k)} = ?" for k in vals) + f" WHERE {where}", list(vals.values()) + [key[k] for k in pk]
        elif op == "delete":
            sql, params = f"DELETE FROM {t} WHERE {where}", [key[k] for k in pk]
        elif op == "insert":
            sql = f"INSERT INTO {t} (" + ", ".join(self.q(k) for k in vals) + ") VALUES (" + ", ".join("?" for _ in vals) + ")"
            params = list(vals.values())
        else:
            raise ValueError("op must be update, insert or delete")
        c = self.rw(h)
        try:
            n = c.execute(sql, params).rowcount
            if op != "insert" and n != 1:
                c.rollback()
                raise ValueError(f"{n} rows matched instead of 1: nothing changed")
            c.commit()
        except Exception:
            c.rollback()
            raise
        return {"affected": n, "sql": sql}

    def relations(self, h, body):
        tables = [r[0] for r in self.rows(h, None, "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY 1")]
        rows = {}
        for t in tables[:300]:
            try:
                rows[t] = int(self.run(h, None, f"SELECT count(*) FROM {self.q(t)}", False, 1)["rows"][0][0])
            except Exception:  # noqa: BLE001 - too slow on a big file: no size for this one
                pass
        return {"tables": tables, "rows": rows, "links": [lk for t in tables for lk in self.fks(h, t)]}

    def close(self, h):
        for c in (h["conn"], h["rw"]):
            if c:
                c.close()


# ─ MongoDB ─

def bson_out(doc):
    """A BSON document as relaxed extended JSON ({"$oid": …}, {"$date": …}): what the page shows and sends back"""
    from bson import json_util
    return json.loads(json_util.dumps(doc, json_options=json_util.RELAXED_JSON_OPTIONS))


def bson_in(obj):
    from bson import json_util
    return json_util.loads(json.dumps(obj))


class Mongo(Engine):
    id, label, port, kind, lang = "mongodb", "MongoDB", 27017, "document", "mongo"
    modules, pip = ("pymongo",), "pymongo"
    fields = ("uri", "host", "port", "user", "password", "database", "authSource", "tls", "tunnel")
    can = ("explain", "edit", "native")

    def open(self, c, host, port, password):
        d = self.driver()
        kw = dict(serverSelectionTimeoutMS=8000, connectTimeoutMS=8000, socketTimeoutMS=(ARGS.timeout + 5) * 1000,
                  appname="db-explorer")
        uri = c.get("_uri")
        if uri:
            if c.get("tunnel", {}).get("type") in ("ssh", "ssm"):
                raise ValueError("with a tunnel, give host and port rather than a URI")
            client = d.MongoClient(uri, **kw)
        else:
            if c.get("user"):
                kw.update(username=c["user"], password=password or "", authSource=c.get("authSource") or "admin")
            if c.get("tls"):
                kw["tls"] = True
            if c.get("tunnel", {}).get("type") in ("ssh", "ssm"):
                kw["directConnection"] = True
            client = d.MongoClient(host, port, **kw)
        info = client.server_info()
        db = c.get("database") or (d.uri_parser.parse_uri(uri).get("database") if uri else None) or "test"
        return {"cfg": c, "client": client, "name": c["name"], "version": "MongoDB " + info.get("version", "?"), "db": db}

    def close(self, h):
        h["client"].close()

    def tree(self, h, path):
        cl = h["client"]
        if not path:
            try:
                dbs = cl.list_databases()
                return [node(d["name"], "database", [d["name"]], detail=size(d.get("sizeOnDisk"))) for d in dbs]
            except Exception:  # noqa: BLE001 - no listDatabases right: the connection's database only
                return [node(h["db"], "database", [h["db"]])]
        db = cl[path[0]]
        if len(path) == 1:
            out = []
            for c in sorted(db.list_collections(), key=lambda c: c["name"]):
                n = ""
                if c.get("type") == "collection":
                    try:
                        n = f"~{db[c['name']].estimated_document_count()} docs"
                    except Exception:  # noqa: BLE001
                        pass
                out.append(node(c["name"], "view" if c.get("type") == "view" else "collection", path + [c["name"]], detail=n,
                                ref={"db": path[0], "collection": c["name"]}))
            return out
        coll = db[path[1]]
        out = []
        for ix in coll.list_indexes():
            out.append(node(ix["name"], "index", path + ["#" + ix["name"]], True,
                            json.dumps(bson_out(ix["key"])), unique=bool(ix.get("unique"))))
        types = {}
        try:
            for doc in coll.aggregate([{"$sample": {"size": 100}}], maxTimeMS=5000):
                for k, v in doc.items():
                    types.setdefault(k, set()).add(type(v).__name__)
        except Exception:  # noqa: BLE001 - a view or no right: no fields
            pass
        for k in sorted(types, key=lambda k: (k != "_id", k)):
            out.append(node(k, "field", path + [k], True, " | ".join(sorted(types[k])), pk=k == "_id"))
        return out

    def query(self, h, body, gate):
        db = h["client"][body.get("db") or h["db"]]
        coll, op, args, mods = parse_mongo(str(body.get("text") or ""))
        lim = max(1, min(int(body.get("limit") or ARGS.max_rows), ARGS.max_rows))
        t0 = time.time()
        if op.startswith("show "):
            names = h["client"].list_database_names() if op in ("show dbs", "show databases") else db.list_collection_names()
            return {"results": [{"docs": [{"name": n} for n in sorted(names)], "count": len(names), "ms": int((time.time() - t0) * 1000), "kind": "read"}]}
        kind = mongo_kind(op, args)
        gate([kind], [{"kind": kind, "verb": op, "text": str(body.get("text"))[:2000]}])
        r = self.run(db[coll], op, args, mods, lim)
        r.update(ms=int((time.time() - t0) * 1000), kind=kind, collection=coll)
        if kind != "read":
            print(f"{now()} write [{h['name']}] {coll}.{op} → {r.get('affected', '?')}")
        return {"results": [r]}

    def run(self, c, op, args, mods, lim):
        a = list(args) + [None] * 3
        tm = ARGS.timeout * 1000
        if op in ("find", "findOne"):
            cur = c.find(a[0] or {}, a[1], max_time_ms=tm)
            explain = False
            for name, ma in mods:
                if name == "sort":
                    cur = cur.sort(list(ma[0].items()) if isinstance(ma[0], dict) else ma[0])
                elif name == "limit":
                    lim = min(lim, int(ma[0])) if ma and int(ma[0]) > 0 else lim
                elif name == "skip":
                    cur = cur.skip(int(ma[0]))
                elif name == "projection":
                    raise ValueError("give the projection as find()'s second argument")
                elif name == "hint":
                    cur = cur.hint(list(ma[0].items()) if isinstance(ma[0], dict) else ma[0])
                elif name == "explain":
                    explain = True
                elif name == "count":
                    return {"docs": [{"count": c.count_documents(a[0] or {}, maxTimeMS=tm)}], "count": 1}
                elif name == "collation":
                    cur = cur.collation(ma[0])
                elif name not in MONGO_CURSOR:
                    raise ValueError(f"unknown cursor method {name}()")
            if explain:
                return {"explain": bson_out(cur.explain())}
            if op == "findOne":
                lim = 1
            docs = list(cur.limit(lim + 1))
            return {"docs": [bson_out(d) for d in docs[:lim]], "count": min(len(docs), lim), "truncated": len(docs) > lim}
        if op == "aggregate":
            pipeline = a[0] or []
            if not isinstance(pipeline, list):
                raise ValueError("aggregate takes a list of stages")
            if any(n == "explain" for n, _ in mods):
                return {"explain": bson_out(c.database.command("explain", {"aggregate": c.name, "pipeline": pipeline, "cursor": {}}, verbosity="queryPlanner"))}
            docs = list(c.aggregate(pipeline + ([] if any("$out" in s or "$merge" in s for s in pipeline) else [{"$limit": lim + 1}]), maxTimeMS=tm))
            return {"docs": [bson_out(d) for d in docs[:lim]], "count": min(len(docs), lim), "truncated": len(docs) > lim}
        if op in ("countDocuments", "count"):
            return {"docs": [{"count": c.count_documents(a[0] or {}, maxTimeMS=tm)}], "count": 1}
        if op == "estimatedDocumentCount":
            return {"docs": [{"count": c.estimated_document_count()}], "count": 1}
        if op == "distinct":
            vals = c.distinct(a[0], a[1] or {}, maxTimeMS=tm)
            return {"docs": [{"value": bson_out({"v": v})["v"]} for v in vals[:lim]], "count": min(len(vals), lim), "truncated": len(vals) > lim}
        if op == "getIndexes":
            return {"docs": [bson_out(i) for i in c.list_indexes()]}
        if op == "stats":
            return {"docs": [bson_out(c.database.command("collStats", c.name))]}
        # changes (gate passed)
        if op == "insertOne":
            r = c.insert_one(a[0])
            return {"affected": 1, "docs": [bson_out({"insertedId": r.inserted_id})]}
        if op == "insertMany":
            r = c.insert_many(a[0])
            return {"affected": len(r.inserted_ids), "docs": [{"inserted": len(r.inserted_ids)}]}
        if op in ("updateOne", "updateMany", "replaceOne"):
            f = {"updateOne": c.update_one, "updateMany": c.update_many, "replaceOne": c.replace_one}[op]
            r = f(a[0] or {}, a[1], **({"upsert": bool(a[2].get("upsert"))} if isinstance(a[2], dict) else {}))
            return {"affected": r.modified_count, "docs": [bson_out({"matched": r.matched_count, "modified": r.modified_count, "upsertedId": r.upserted_id})]}
        if op in ("deleteOne", "deleteMany"):
            r = (c.delete_one if op == "deleteOne" else c.delete_many)(a[0] or {})
            return {"affected": r.deleted_count, "docs": [{"deleted": r.deleted_count}]}
        if op == "createIndex":
            return {"docs": [{"created": c.create_index(list(a[0].items()), **(a[1] or {}))}], "affected": 1}
        if op == "dropIndex":
            c.drop_index(a[0] if isinstance(a[0], str) else list(a[0].items()))
            return {"docs": [{"dropped": True}], "affected": 1}
        if op == "drop":
            c.drop()
            return {"docs": [{"dropped": c.name}], "affected": 1}
        if op.startswith("findOneAnd"):
            f = {"findOneAndUpdate": lambda: c.find_one_and_update(a[0], a[1]), "findOneAndReplace": lambda: c.find_one_and_replace(a[0], a[1]),
                 "findOneAndDelete": lambda: c.find_one_and_delete(a[0])}[op]
            d = f()
            return {"docs": [bson_out(d)] if d else [], "affected": 1 if d else 0}
        raise ValueError(f"unknown operation {op}")

    def browse(self, h, body):
        ref = body["ref"]
        lim, off = limit_of(body), max(0, int(body.get("offset") or 0))
        c = h["client"][ref["db"]][ref["collection"]]
        flt = body.get("where") if isinstance(body.get("where"), dict) else body.get("filter")
        flt = bson_in(flt) if isinstance(flt, dict) else {}
        docs = list(c.find(flt, max_time_ms=ARGS.timeout * 1000).sort("_id", 1).skip(off).limit(lim + 1))
        fields = sorted({k for d in docs for k in d})
        return {"docs": [bson_out(d) for d in docs[:lim]], "count": min(len(docs), lim), "truncated": len(docs) > lim,
                "offset": off, "pk": ["_id"], "editable": True, "fks": self.fks_out(h, ref, fields), "refs": True}

    # A MongoDB database has no foreign keys: a field customer_id (or customerId) is taken as pointing to the _id of the
    # collection customer, customers… when there is one

    @staticmethod
    def id_base(field):
        m = re.match(r"^(.+?)(_id|Id|ID)$", field)
        return m.group(1).lower() if m and field != "_id" else None

    @staticmethod
    def names_for(base):
        return {base, base + "s", base + "es", base[:-1] + "ies" if base.endswith("y") else base}

    @staticmethod
    def singular(name):
        n = name.lower()
        return {n, n[:-3] + "y" if n.endswith("ies") else n, n[:-2] if n.endswith("es") else n, n[:-1] if n.endswith("s") else n}

    def fks_out(self, h, ref, fields):
        try:
            colls = h["client"][ref["db"]].list_collection_names()
        except Exception:  # noqa: BLE001
            return []
        low = {c.lower(): c for c in colls}
        out = []
        for f in fields:
            base = self.id_base(f)
            target = next((low[n] for n in sorted(self.names_for(base)) if n in low), None) if base else None
            if target:
                out.append({"name": f, "cols": [f], "refCols": ["_id"], "label": target, "ref": {"db": ref["db"], "collection": target}})
        return out

    def refs(self, h, body):
        ref, row = body["ref"], body.get("row") or {}
        if "_id" not in row:
            raise ValueError("no _id in this document")
        db = h["client"][ref["db"]]
        key = bson_in({"v": row["_id"]})["v"]
        bases = self.singular(ref["collection"])
        out = []
        for coll in sorted(db.list_collection_names())[:100]:
            c = db[coll]
            try:
                sample = c.find_one({}, max_time_ms=3000) or {}
                fields = {k for k in sample if self.id_base(k) in bases}
                for doc in c.aggregate([{"$sample": {"size": 20}}], maxTimeMS=3000):
                    fields |= {k for k in doc if self.id_base(k) in bases}
            except Exception:  # noqa: BLE001 - a view or no right
                continue
            for f in sorted(fields):
                g = {"name": f, "cols": [f], "refCols": ["_id"], "label": coll, "ref": {"db": ref["db"], "collection": coll}, "count": None}
                try:
                    g["count"] = c.count_documents({f: key}, maxTimeMS=5000)
                except Exception as e:  # noqa: BLE001
                    g["error"] = scrub(str(e))
                out.append(g)
        return {"refs": out}

    def explain(self, h, body):
        db = h["client"][body.get("db") or h["db"]]
        coll, op, args, mods = parse_mongo(str(body.get("text") or ""))
        if op not in ("find", "aggregate", "findOne"):
            raise ValueError("explain works on find() and aggregate()")
        verbosity = "executionStats" if body.get("analyze") else "queryPlanner"
        c = db[coll]
        if op == "aggregate":
            plan = db.command("explain", {"aggregate": coll, "pipeline": args[0] if args else [], "cursor": {}}, verbosity=verbosity)
        else:
            cmd = {"find": coll, "filter": args[0] if args else {}}
            for name, ma in mods:
                if name in ("sort", "limit", "skip", "hint") and ma:
                    cmd[name] = ma[0]
            if len(args) > 1 and args[1]:
                cmd["projection"] = args[1]
            plan = db.command("explain", cmd, verbosity=verbosity)
        p = bson_out(plan)
        win = p.get("queryPlanner", {}).get("winningPlan", {})
        lines = []

        def walk(s, d=0):
            if not isinstance(s, dict):
                return
            st = s.get("stage") or s.get("queryPlan", {}).get("stage")
            if st:
                lines.append("  " * d + "→ " + st + (f" {s.get('indexName')}" if s.get("indexName") else ""))
            for k in ("inputStage", "queryPlan"):
                if isinstance(s.get(k), dict):
                    walk(s[k], d + 1)
            for x in s.get("inputStages", []):
                walk(x, d + 1)
        walk(win)
        es = p.get("executionStats")
        if es:
            lines.append(f"\n{es.get('nReturned')} returned · {es.get('totalKeysExamined')} keys · {es.get('totalDocsExamined')} docs examined · {es.get('executionTimeMillis')} ms")
        del c
        return {"text": "\n".join(lines) or json.dumps(win, indent=1)[:4000], "plan": p}

    def edit(self, h, body):
        ref = body["ref"]
        c = h["client"][ref["db"]][ref["collection"]]
        op = body.get("op")
        if op == "insert":
            r = c.insert_one(bson_in(body.get("doc") or {}))
            return {"affected": 1, "id": bson_out({"i": r.inserted_id})["i"]}
        key = bson_in(body.get("key") or {})
        if set(key) != {"_id"}:
            raise ValueError("the key must be the document's _id")
        if op == "update":
            doc = bson_in(body.get("doc") or {})
            doc.pop("_id", None)
            r = c.replace_one(key, doc)
            n = r.matched_count
        elif op == "delete":
            n = c.delete_one(key).deleted_count
        else:
            raise ValueError("op must be update, insert or delete")
        if n != 1:
            raise ValueError(f"{n} documents matched instead of 1")
        return {"affected": n}


# ─ DynamoDB ─

class Dynamo(Engine):
    id, label, port, kind, lang = "dynamodb", "DynamoDB", 0, "document", "partiql"
    modules, pip = ("boto3",), "boto3"
    fields = ("profile", "region", "endpoint")
    can = ("edit", "native")

    def open(self, c, host, port, password):
        import boto3
        from botocore.config import Config
        ep = str(c.get("endpoint") or "").strip() or None
        if ep and not re.match(r"^https?://", ep):
            raise ValueError("endpoint must start with http:// or https://")
        local = bool(ep and re.match(r"^https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?/?$", ep))
        sess = boto3.Session(profile_name=c.get("profile") or None, region_name=c.get("region") or None)
        kw = {}
        if local and sess.get_credentials() is None:  # DynamoDB Local takes any key
            kw = dict(aws_access_key_id="local", aws_secret_access_key="local")
        region = c.get("region") or sess.region_name or "us-east-1"
        cl = sess.client("dynamodb", region_name=region, endpoint_url=ep,
                         config=Config(connect_timeout=8, read_timeout=ARGS.timeout, retries={"max_attempts": 2}), **kw)
        h = {"cfg": c, "client": cl, "name": c["name"], "region": region, "local": local,
             "version": f"DynamoDB {'local ' + ep if ep else region}", "desc": {}}
        cl.list_tables(Limit=1)
        return h

    def tables(self, h):
        out, kw = [], {}
        while True:
            r = h["client"].list_tables(**kw)
            out += r.get("TableNames", [])
            if not r.get("LastEvaluatedTableName"):
                return out
            kw["ExclusiveStartTableName"] = r["LastEvaluatedTableName"]

    def describe(self, h, table, fresh=False):
        if fresh or table not in h["desc"]:
            h["desc"][table] = (h["client"].describe_table(TableName=table)["Table"], time.time())
        return h["desc"][table][0]

    def tree(self, h, path):
        if not path:
            return [node(t, "table", [t], ref={"table": t}) for t in self.tables(h)]
        d = self.describe(h, path[0], fresh=True)
        types = {a["AttributeName"]: a["AttributeType"] for a in d.get("AttributeDefinitions", [])}
        ks = lambda keys: " · ".join(f"{k['AttributeName']} ({'PK' if k['KeyType'] == 'HASH' else 'SK'}, {types.get(k['AttributeName'], '?')})" for k in keys)  # noqa: E731
        bill = d.get("BillingModeSummary", {}).get("BillingMode") or ("PROVISIONED" if d.get("ProvisionedThroughput", {}).get("ReadCapacityUnits") else "")
        out = [node("key", "info", path + ["key"], True, ks(d["KeySchema"]), pk=True),
               node("items", "info", path + ["items"], True, f"~{d.get('ItemCount', 0)} · {size(d.get('TableSizeBytes', 0))}"),
               node("billing", "info", path + ["billing"], True, bill + (f" · {d['ProvisionedThroughput']['ReadCapacityUnits']} RCU / {d['ProvisionedThroughput']['WriteCapacityUnits']} WCU" if bill == "PROVISIONED" else ""))]
        for g in d.get("GlobalSecondaryIndexes", []):
            out.append(node(g["IndexName"], "index", path + ["#" + g["IndexName"]], True, "GSI · " + ks(g["KeySchema"]) + f" · {g.get('Projection', {}).get('ProjectionType', '')}"))
        for g in d.get("LocalSecondaryIndexes", []):
            out.append(node(g["IndexName"], "index", path + ["#" + g["IndexName"]], True, "LSI · " + ks(g["KeySchema"])))
        return out

    def items_out(self, items):
        from boto3.dynamodb.types import TypeDeserializer
        de = TypeDeserializer()

        def conv(v):
            if isinstance(v, decimal.Decimal):
                return int(v) if v == v.to_integral_value() and abs(v) < 2 ** 53 else float(v)
            if isinstance(v, (set, frozenset)):
                return {"$set": sorted((conv(x) for x in v), key=str)}
            if isinstance(v, dict):
                return {k: conv(x) for k, x in v.items()}
            if isinstance(v, list):
                return [conv(x) for x in v]
            if hasattr(v, "value") and isinstance(getattr(v, "value"), bytes):
                return {"$binary": base64.b64encode(v.value).decode()}
            return v
        return [{k: conv(de.deserialize(v)) for k, v in it.items()} for it in items]

    def item_in(self, obj):
        from boto3.dynamodb.types import Binary, TypeSerializer
        se = TypeSerializer()

        def conv(v):
            if isinstance(v, bool) or v is None or isinstance(v, str):
                return v
            if isinstance(v, (int, float)):
                return decimal.Decimal(str(v))
            if isinstance(v, dict):
                if set(v) == {"$set"}:
                    return set(conv(x) for x in v["$set"])
                if set(v) == {"$binary"}:
                    return Binary(base64.b64decode(v["$binary"]))
                return {k: conv(x) for k, x in v.items()}
            if isinstance(v, list):
                return [conv(x) for x in v]
            return v
        if not isinstance(obj, dict):
            raise ValueError("an item is a JSON object")
        return {k: se.serialize(conv(v)) for k, v in obj.items()}

    def estimate(self, h, table, index, mode, consistent, limit):
        d = self.describe(h, table)
        n, b = d.get("ItemCount", 0), d.get("TableSizeBytes", 0)
        if index:
            for g in d.get("GlobalSecondaryIndexes", []) + d.get("LocalSecondaryIndexes", []):
                if g["IndexName"] == index:
                    n, b = g.get("ItemCount", n), g.get("IndexSizeBytes", b)
        avg = b / n if n else 0
        per = 1 if consistent else 0.5
        full = math.ceil(b / 4096) * per if b else 0
        page = min(1024 * 1024, b, avg * limit) if limit else min(b, 1024 * 1024)
        return {"items": n, "bytes": b, "avgItem": round(avg), "fullScanRcu": full,
                "pageRcu": math.ceil(page / 4096) * per if page else per, "note": "DynamoDB updates ItemCount and size about every 6 hours"}

    def native(self, h, body, gate):
        op = body.get("op")
        cl = h["client"]
        table = str(body.get("table") or "")
        if op == "describe":  # keys of the table and of its indexes, for the page's Query form
            d = self.describe(h, table, fresh=True)
            types = {a["AttributeName"]: a["AttributeType"] for a in d.get("AttributeDefinitions", [])}
            ks = lambda keys: [{"name": k["AttributeName"], "role": "pk" if k["KeyType"] == "HASH" else "sk", "type": types.get(k["AttributeName"], "S")} for k in keys]  # noqa: E731
            return {"table": table, "keys": ks(d["KeySchema"]), "items": d.get("ItemCount", 0), "bytes": d.get("TableSizeBytes", 0),
                    "indexes": [{"name": g["IndexName"], "kind": kind, "keys": ks(g["KeySchema"])} for kind in ("GSI", "LSI")
                                for g in d.get("GlobalSecondaryIndexes" if kind == "GSI" else "LocalSecondaryIndexes", [])]}
        if op == "estimate":
            return self.estimate(h, table, body.get("index"), body.get("mode"), bool(body.get("consistent")), int(body.get("limit") or 0))
        if op not in ("query", "scan"):
            raise ValueError("op must be query, scan or estimate")
        gate(["read"], [])
        lim = max(1, min(int(body.get("limit") or 100), ARGS.max_rows))
        kw = {"TableName": table, "ReturnConsumedCapacity": "TOTAL", "ConsistentRead": bool(body.get("consistent"))}
        if body.get("index"):
            kw["IndexName"] = str(body["index"])
            if kw["ConsistentRead"] and any(g["IndexName"] == kw["IndexName"] for g in self.describe(h, table).get("GlobalSecondaryIndexes", [])):
                raise ValueError("a global secondary index has no strongly consistent read")
        names = body.get("names") or {}
        values = body.get("values") or {}
        if op == "query":
            if not body.get("keyCondition"):
                raise ValueError("a Query needs a key condition (partition key = value)")
            kw["KeyConditionExpression"] = str(body["keyCondition"])
            kw["ScanIndexForward"] = body.get("forward", True) is not False
        if body.get("filter"):
            kw["FilterExpression"] = str(body["filter"])
        if body.get("projection"):
            kw["ProjectionExpression"] = str(body["projection"])
        if names:
            kw["ExpressionAttributeNames"] = {str(k): str(v) for k, v in names.items()}
        if values:
            kw["ExpressionAttributeValues"] = self.item_in(values)
        if body.get("startKey"):
            kw["ExclusiveStartKey"] = self.item_in(body["startKey"])
        items, rcu, scanned, pages, last = [], 0.0, 0, 0, None
        t0 = time.time()
        f = cl.query if op == "query" else cl.scan
        max_pages = max(1, min(int(body.get("maxPages") or 10), 100))
        while len(items) < lim and pages < max_pages:
            kw["Limit"] = lim - len(items)
            r = f(**kw)
            pages += 1
            items += r.get("Items", [])
            scanned += r.get("ScannedCount", 0)
            rcu += (r.get("ConsumedCapacity") or {}).get("CapacityUnits") or 0
            last = r.get("LastEvaluatedKey")
            if not last:
                break
            kw["ExclusiveStartKey"] = last
        return {"docs": self.items_out(items), "count": len(items), "scanned": scanned, "rcu": rcu, "pages": pages,
                "lastKey": self.items_out([last])[0] if last else None, "truncated": bool(last), "ms": int((time.time() - t0) * 1000),
                "estimate": self.estimate(h, table, body.get("index"), op, bool(body.get("consistent")), lim)}

    def query(self, h, body, gate):
        """PartiQL: SELECT for reads; INSERT / UPDATE / DELETE once allowed and confirmed"""
        stmt = str(body.get("text") or "").strip().rstrip(";")
        if not stmt:
            raise ValueError("nothing to run")
        w = sql_words(stmt)
        kind = "read" if w and w[0] == "SELECT" else ("destructive" if w and w[0] in ("DELETE", "UPDATE") and "WHERE" not in w else "write")
        gate([kind], [{"kind": kind, "verb": w[0] if w else "?", "text": stmt[:2000]}])
        lim = max(1, min(int(body.get("limit") or ARGS.max_rows), ARGS.max_rows))
        kw = {"Statement": stmt, "ReturnConsumedCapacity": "TOTAL"}
        items, rcu, t0, tok = [], 0.0, time.time(), None
        while True:
            if tok:
                kw["NextToken"] = tok
            if kind == "read":
                kw["Limit"] = min(lim - len(items), 1000)
            r = h["client"].execute_statement(**kw)
            items += r.get("Items", [])
            rcu += (r.get("ConsumedCapacity") or {}).get("CapacityUnits") or 0
            tok = r.get("NextToken")
            if not tok or len(items) >= lim or kind != "read":
                break
        if kind != "read":
            print(f"{now()} write [{h['name']}] PartiQL {w[0] if w else '?'}")
        return {"results": [{"docs": self.items_out(items[:lim]), "count": min(len(items), lim), "truncated": bool(tok),
                             "rcu": rcu, "ms": int((time.time() - t0) * 1000), "kind": kind, "affected": None if kind == "read" else 1}]}

    def keys_of(self, h, table):
        return [k["AttributeName"] for k in self.describe(h, table)["KeySchema"]]

    def browse(self, h, body):
        ref = body["ref"]
        where = body.get("where")
        if isinstance(where, dict) and where:  # following a reference: a Query on the table or on an index, never a Scan
            index, keys = self.key_for(h, ref["table"], list(where))
            r = self.native(h, {"op": "query", "table": ref["table"], "index": index, "limit": limit_of(body), "startKey": body.get("startKey"),
                                "maxPages": 1, "keyCondition": " AND ".join(f"#k{i} = :v{i}" for i in range(len(keys))),
                                "names": {f"#k{i}": k for i, k in enumerate(keys)}, "values": {f":v{i}": where[k] for i, k in enumerate(keys)}},
                            lambda *a: None)
            editable = index is None
        else:
            r = self.native(h, {"op": "scan", "table": ref["table"], "limit": limit_of(body), "startKey": body.get("startKey"), "maxPages": 1}, lambda *a: None)
            editable = True
        fields = sorted({k for d in r["docs"] for k in d})
        r.update(pk=self.keys_of(h, ref["table"]), editable=editable, fks=self.fks_out(h, ref, fields), refs=True)
        return r

    # DynamoDB has no foreign keys either: an attribute is taken as pointing to another table when it is named like that
    # table's partition key (or table_id / tableId); following one is a Query, never a Scan

    def key_sets(self, h, table):
        """[(index or None, hash, range or None)] of a table and of its global secondary indexes"""
        d = self.describe(h, table)
        ks = lambda keys: ({k["KeyType"]: k["AttributeName"] for k in keys})  # noqa: E731
        out = [(None, ks(d["KeySchema"]))]
        out += [(g["IndexName"], ks(g["KeySchema"])) for g in d.get("GlobalSecondaryIndexes", [])]
        return [(i, k.get("HASH"), k.get("RANGE")) for i, k in out]

    def key_for(self, h, table, attrs):
        for index, hk, rk in self.key_sets(h, table):
            if hk in attrs and set(attrs) <= {hk, rk}:
                return index, [a for a in (hk, rk) if a in attrs]
        raise ValueError(f"{table}: no key or index on {', '.join(attrs)}, and a Scan is not run to follow a reference")

    def fks_out(self, h, ref, fields):
        own = self.key_sets(h, ref["table"])[0][1]
        out = []
        try:
            others = [t for t in self.tables(h) if t != ref["table"]][:50]
        except Exception:  # noqa: BLE001
            return []
        for f in fields:
            if f == own:
                continue
            base = Mongo.id_base(f)
            for t in others:
                try:
                    hk = self.key_sets(h, t)[0][1]
                except Exception:  # noqa: BLE001
                    continue
                if f == hk or (base and t.lower() in Mongo.names_for(base) and hk):
                    out.append({"name": f, "cols": [f], "refCols": [hk], "label": t, "ref": {"table": t}})
                    break
        return out

    def refs(self, h, body):
        ref, row = body["ref"], body.get("row") or {}
        own = self.key_sets(h, ref["table"])[0][1]
        if own not in row:
            raise ValueError(f"no {own} in this item")
        names = {b + suf for b in Mongo.singular(ref["table"]) for suf in ("_id", "Id")}
        if own.lower() not in ("id", "pk", "_id", "key"):  # a generic name says nothing about the table
            names.add(own)
        out = []
        for t in self.tables(h)[:50]:
            try:
                sets = self.key_sets(h, t)
            except Exception:  # noqa: BLE001
                continue
            for index, hk, _ in sets:
                if hk not in names or (t == ref["table"] and index is None):
                    continue
                g = {"name": index or hk, "cols": [hk], "refCols": [own], "label": t + (f" · {index}" if index else ""),
                     "ref": {"table": t}, "count": None}
                try:
                    kw = {"TableName": t, "Select": "COUNT", "KeyConditionExpression": "#k = :v", "ExpressionAttributeNames": {"#k": hk},
                          "ExpressionAttributeValues": self.item_in({":v": row[own]})}
                    if index:
                        kw["IndexName"] = index
                    n, pages = 0, 0
                    while pages < 10:
                        r = h["client"].query(**kw)
                        n, pages = n + r.get("Count", 0), pages + 1
                        if not r.get("LastEvaluatedKey"):
                            break
                        kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]
                    g["count"] = n
                except Exception as e:  # noqa: BLE001
                    g["error"] = scrub(str(e))
                out.append(g)
        return {"refs": out}

    def edit(self, h, body):
        table = body["ref"]["table"]
        keys = self.keys_of(h, table)
        op = body.get("op")
        cl = h["client"]
        names = {f"#k{i}": k for i, k in enumerate(keys)}
        if op in ("update", "insert"):
            doc = body.get("doc") or {}
            if any(k not in doc for k in keys):
                raise ValueError(f"the item needs its key: {', '.join(keys)}")
            if op == "update" and {k: doc[k] for k in keys} != (body.get("key") or {}):
                raise ValueError("the key of an item cannot change: insert a new one instead")
            cond = " AND ".join(f"attribute_exists(#k{i})" if op == "update" else f"attribute_not_exists(#k{i})" for i in range(len(keys)))
            r = cl.put_item(TableName=table, Item=self.item_in(doc), ConditionExpression=cond, ExpressionAttributeNames=names,
                            ReturnConsumedCapacity="TOTAL")
        elif op == "delete":
            key = body.get("key") or {}
            if set(key) != set(keys):
                raise ValueError(f"the key is {', '.join(keys)}")
            r = cl.delete_item(TableName=table, Key=self.item_in(key), ConditionExpression=" AND ".join(f"attribute_exists(#k{i})" for i in range(len(keys))),
                               ExpressionAttributeNames=names, ReturnConsumedCapacity="TOTAL")
        else:
            raise ValueError("op must be update, insert or delete")
        return {"affected": 1, "wcu": (r.get("ConsumedCapacity") or {}).get("CapacityUnits")}


# ─ Redis ─

def rdec(v):
    if isinstance(v, bytes):
        try:
            return v.decode("utf-8")
        except UnicodeDecodeError:
            return "\\x" + v[:CELL_MAX // 2].hex()
    if isinstance(v, (list, tuple)):
        return [rdec(x) for x in v]
    if isinstance(v, dict):
        return {str(rdec(k)): rdec(x) for k, x in v.items()}
    if isinstance(v, set):
        return sorted(rdec(x) for x in v)
    return cell(v)


class Redis(Engine):
    id, label, port, kind, lang = "redis", "Redis / Valkey", 6379, "keyvalue", "redis"
    modules, pip = ("redis",), "redis"
    fields = ("host", "port", "user", "password", "database", "tls", "tunnel")
    can = ()

    def open(self, c, host, port, password):
        h = {"cfg": c, "host": host, "port": port, "password": password, "clients": {}, "name": c["name"],
             "db": int(c.get("database") or 0) if str(c.get("database") or "0").isdigit() else 0}
        info = self.r(h, h["db"]).info("server")
        h["version"] = f"Redis {info.get('redis_version', '?')}" + (f" (Valkey {info['valkey_version']})" if info.get("valkey_version") else "")
        return h

    def r(self, h, db):
        db = int(db)
        if db not in h["clients"]:
            d = self.driver()
            h["clients"][db] = d.Redis(host=h["host"], port=h["port"], db=db, username=h["cfg"].get("user") or None,
                                       password=h["password"] or None, ssl=bool(h["cfg"].get("tls")), socket_timeout=ARGS.timeout,
                                       socket_connect_timeout=8, client_name="db-explorer")
        return h["clients"][db]

    def close(self, h):
        for c in h["clients"].values():
            c.close()

    def tree(self, h, path):
        r = self.r(h, h["db"])
        if not path:
            ks = r.info("keyspace")
            dbs = sorted({h["db"], *(int(k[2:]) for k in ks if k.startswith("db"))})
            return [node(f"db{d}", "database", [f"db{d}"], detail=f"{ks.get(f'db{d}', {}).get('keys', 0)} keys") for d in dbs]
        db = int(path[0][2:])
        r = self.r(h, db)
        prefix = path[1] if len(path) > 1 else ""
        keys, cur = [], 0
        while True:
            cur, batch = r.scan(cur, match=(prefix.replace("[", "\\[").replace("*", "\\*").replace("?", "\\?") + "*") if prefix else None, count=500)
            keys += [rdec(k) for k in batch]
            if cur == 0 or len(keys) >= 5000:
                break
        more = cur != 0
        keys.sort()
        if len(keys) > 200:  # group by the next segment
            groups = {}
            for k in keys:
                rest = k[len(prefix):]
                seg = re.split(r"([:/.])", rest, maxsplit=1)
                g = prefix + (seg[0] + seg[1] if len(seg) > 1 else rest)
                groups.setdefault(g, []).append(k)
            out = []
            for g, ks in sorted(groups.items()):
                if len(ks) == 1 and ks[0] == g:
                    out.append(node(g, "key", [path[0], g], True, ref={"db": db, "key": g}))
                else:
                    out.append(node(g + "*", "group", [path[0], g], detail=f"{len(ks)}{'+' if more else ''} keys"))
            return out
        p = r.pipeline(transaction=False)
        for k in keys:
            p.type(k)
        types = [rdec(t) for t in p.execute()]
        out = [node(k, "key", [path[0], k], True, t, ref={"db": db, "key": k}) for k, t in zip(keys, types)]
        if more:
            out.append(node("…", "info", path + ["…"], True, "more keys: narrow with a prefix in the editor (SCAN 0 MATCH prefix*)"))
        return out

    def browse(self, h, body):
        ref = body["ref"]
        r = self.r(h, ref["db"])
        k = ref["key"]
        lim = limit_of(body)
        t = rdec(r.type(k))
        ttl = r.ttl(k)
        cols, rows = [{"name": "value"}], []
        if t == "string":
            rows = [[rdec(r.get(k))]]
        elif t == "hash":
            cols = [{"name": "field"}, {"name": "value"}]
            rows = [[rdec(a), rdec(b)] for a, b in list(r.hscan_iter(k, count=500))[:lim]]
        elif t == "list":
            cols = [{"name": "#"}, {"name": "value"}]
            rows = [[i, rdec(v)] for i, v in enumerate(r.lrange(k, 0, lim - 1))]
        elif t == "set":
            rows = [[rdec(v)] for v in list(r.sscan_iter(k, count=500))[:lim]]
        elif t == "zset":
            cols = [{"name": "member"}, {"name": "score"}]
            rows = [[rdec(m), s] for m, s in r.zrange(k, 0, lim - 1, withscores=True)]
        elif t == "stream":
            cols = [{"name": "id"}, {"name": "fields"}]
            rows = [[rdec(i), rdec(f)] for i, f in r.xrange(k, count=lim)]
        else:
            rows = [[f"({t}: use the editor)"]]
        n = {"string": lambda: 1, "hash": lambda: r.hlen(k), "list": lambda: r.llen(k), "set": lambda: r.scard(k),
             "zset": lambda: r.zcard(k), "stream": lambda: r.xlen(k)}.get(t, lambda: len(rows))()
        res = result(cols, rows, n > len(rows))
        res.update(keyType=t, ttl=ttl, total=n, key=k)
        return res

    def query(self, h, body, gate):
        db = body.get("db")
        db = int(str(db)[2:]) if isinstance(db, str) and db.startswith("db") else int(db or h["db"])
        cmds = []
        for line in str(body.get("text") or "").splitlines():
            line = line.strip()
            if line and not line.startswith(("#", "//")):
                try:
                    cmds.append(shlex.split(line))
                except ValueError as e:
                    raise ValueError(f"{line[:40]}: {e}")
        if not cmds:
            raise ValueError("nothing to run")
        if len(cmds) > 50:
            raise ValueError("at most 50 commands at a time")
        kinds = [redis_kind(c) for c in cmds]
        gate(kinds, [{"kind": k, "verb": c[0].upper(), "text": " ".join(c)[:2000]} for k, c in zip(kinds, cmds)])
        r = self.r(h, db)
        out = []
        for c, k in zip(cmds, kinds):
            t0 = time.time()
            try:
                v = rdec(r.execute_command(*c))
            except Exception as e:  # noqa: BLE001
                out.append({"error": scrub(str(e)), "statement": c[0].upper(), "kind": k})
                break
            if k != "read":
                print(f"{now()} write [{h['name']}] db{db} {c[0].upper()}")
            if isinstance(v, dict):
                res = result([{"name": "field"}, {"name": "value"}], [[a, b] for a, b in v.items()])
            elif isinstance(v, list):
                if c[0].upper() in ("SCAN", "HSCAN", "SSCAN", "ZSCAN") and len(v) == 2 and isinstance(v[1], list):
                    res = result([{"name": "value"}], [[x] for x in v[1]], message=f"cursor {v[0]}")
                else:
                    res = result([{"name": "#"}, {"name": "value"}], [[i, x] for i, x in enumerate(v)])
            else:
                if isinstance(v, str) and c[0].upper() == "INFO":
                    rows = [ln.split(":", 1) for ln in v.splitlines() if ":" in ln]
                    res = result([{"name": "field"}, {"name": "value"}], rows)
                else:
                    res = result([{"name": "value"}], [[v]])
            res.update(statement=" ".join(c)[:300], kind=k, ms=int((time.time() - t0) * 1000))
            out.append(res)
        return {"results": out}


ENGINES = {e.id: e for e in (Postgres(), Mysql(), Sqlite(), Mongo(), Dynamo(), Redis())}


# ── Sessions ───────────────────────────────────────────────────────────────────────────────────────────────────────

SECRETS_SEEN = set()  # every password in use, scrubbed from error messages


def scrub(msg):
    for s in SECRETS_SEEN:
        if s and len(s) >= 3:
            msg = msg.replace(s, "****")
    return re.sub(r"(://[^:/@\s]+:)[^@\s]+@", r"\1****@", msg)


class Sessions:
    def __init__(self, store):
        self.store, self.open_, self.lock = store, {}, threading.Lock()

    def password(self, c, given):
        if given:
            return given
        p = self.store.password(c["id"]) if c.get("id") else None
        if p:
            return p
        env = c.get("passwordEnv")
        if env and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", env) and os.environ.get(env):
            return os.environ[env]
        e = c.get("engine")
        if e == "mysql" and os.environ.get("MYSQL_PWD"):
            return os.environ["MYSQL_PWD"]
        if e == "redis" and os.environ.get("REDISCLI_AUTH"):
            return os.environ["REDISCLI_AUTH"]
        return None  # PostgreSQL: libpq reads PGPASSWORD and ~/.pgpass; MySQL: ~/.my.cnf

    def connect(self, cid, conn=None, password=None):
        c = dict(conn or self.store.conns.get(cid) or {})
        if not c:
            raise ValueError("unknown connection")
        c.setdefault("name", "test")
        eng = ENGINES.get(c.get("engine"))
        if not eng:
            raise ValueError("unknown engine")
        if not eng.available():
            raise ValueError(f"{eng.label}: driver missing, pip3 install {eng.pip}")
        if conn is None:
            c["_uri"] = self.store.uri(cid)
        elif isinstance(conn.get("uri"), str) and "****" not in conn["uri"]:
            c["_uri"] = conn["uri"]
        elif cid:
            c["_uri"] = self.store.uri(cid)
        env = c.get("uriEnv")
        if not c.get("_uri") and env and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", str(env)):
            c["_uri"] = os.environ.get(env, "")  # the URI stays in your environment: MONGODB_URI…
        pw = self.password(c, password)
        if pw:
            SECRETS_SEEN.add(pw)
        if c.get("_uri"):
            m = re.search(r"://[^:/@]+:([^@]+)@", c["_uri"])
            if m:
                SECRETS_SEEN.add(m.group(1))
        host = str(c.get("host") or "127.0.0.1").strip()
        port = int(c.get("port") or eng.port or 0)
        tun = None
        t = c.get("tunnel") or {}
        if t.get("type") in ("ssh", "ssm") and eng.port:
            tun = Tunnel(t, host, port)
            host, port = "127.0.0.1", tun.port
        try:
            h = eng.open(c, host, port, pw)
        except Exception:
            if tun:
                tun.close()
            raise
        h.update(engine=eng, tunnel=tun, lock=threading.Lock(), cid=cid or "", readOnly=bool(c.get("readOnly")))
        return h

    def get(self, cid):
        with self.lock:
            h = self.open_.get(cid)
        if h:
            return h
        h = self.connect(cid)
        with self.lock:
            old = self.open_.get(cid)
            if old:
                self.drop(h)
                return old
            self.open_[cid] = h
        print(f"{now()} connected [{h['name']}] {h.get('version', '')}" + (f" via {h['tunnel'] and (h['cfg'].get('tunnel') or {}).get('type')} tunnel" if h["tunnel"] else ""))
        return h

    def drop(self, h):
        try:
            h["engine"].close(h)
        except Exception:  # noqa: BLE001
            pass
        if h.get("tunnel"):
            h["tunnel"].close()

    def close(self, cid):
        with self.lock:
            h = self.open_.pop(cid, None)
        if h:
            self.drop(h)
            print(f"{now()} closed [{h['name']}]")

    def close_all(self):
        for cid in list(self.open_):
            self.close(cid)


# ── HTTP ───────────────────────────────────────────────────────────────────────────────────────────────────────────

def parse_args():
    p = argparse.ArgumentParser(description="Local bridge between https://duvoux.net/db and your databases.")
    p.add_argument("--port", type=int, default=8795, help="local port (default 8795)")
    p.add_argument("--write", action="store_true", help="allow changes (each one confirmed in the page)")
    p.add_argument("--origin", action="append", default=[], help="another page allowed to use the bridge (repeatable)")
    p.add_argument("--no-default-origin", action="store_true", help="do not allow https://duvoux.net")
    p.add_argument("--store", default=os.path.join(CONF_DIR, "connections.json"), help="saved connections (default ~/.config/db-explorer/connections.json)")
    p.add_argument("--no-store", action="store_true", help="keep connections and passwords in memory only")
    p.add_argument("--no-keyring", action="store_true", help="never use the OS keychain, even if the keyring package is installed")
    p.add_argument("--max-rows", type=int, default=1000, help="most rows of one result (default 1000, at most 50000)")
    p.add_argument("--timeout", type=int, default=30, help="statement timeout in seconds (default 30)")
    p.add_argument("--exit-on-stdin-eof", action="store_true", help=argparse.SUPPRESS)
    a = p.parse_args()
    a.max_rows = max(10, min(a.max_rows, 50000))
    a.timeout = max(1, min(a.timeout, 3600))
    return a


def discover():
    """Connections your tools already describe: ~/.pgpass, ~/.my.cnf, PG*/DATABASE_URL… variables, AWS profiles.
    Only names, hosts and users: never a password."""
    out = []
    for e in pgpass_entries()[:20]:
        out.append({"engine": "postgres", "name": f"{e['user'] or 'pg'}@{e['host']}", "source": "~/.pgpass", **e})
    if os.environ.get("PGHOST") or os.environ.get("PGDATABASE"):
        out.append({"engine": "postgres", "name": "PG* variables", "source": "PGHOST / PGUSER / PGDATABASE",
                    "host": os.environ.get("PGHOST", "localhost"), "port": int(os.environ.get("PGPORT") or 5432),
                    "user": os.environ.get("PGUSER", ""), "database": os.environ.get("PGDATABASE", "")})
    m = mycnf_client()
    if m:
        out.append({"engine": "mysql", "name": f"{m.get('user', 'mysql')}@{m.get('host', 'localhost')}", "source": "~/.my.cnf",
                    "host": m.get("host", "localhost"), "port": int(m.get("port") or 3306), "user": m.get("user", ""),
                    "database": m.get("database", "")})
    for var in ("DATABASE_URL", "MONGODB_URI", "MONGO_URL", "REDIS_URL", "MYSQL_URL", "POSTGRES_URL"):
        u = os.environ.get(var)
        if not u:
            continue
        try:
            s = urlsplit(u)
        except ValueError:
            continue
        eng = {"postgres": "postgres", "postgresql": "postgres", "mysql": "mysql", "mariadb": "mysql", "mongodb": "mongodb",
               "mongodb+srv": "mongodb", "redis": "redis", "rediss": "redis"}.get(s.scheme)
        if not eng:
            continue
        d = {"engine": eng, "name": var, "source": "$" + var, "passwordEnv": "", "host": s.hostname or "", "port": s.port or ENGINES[eng].port,
             "user": s.username or "", "database": (s.path or "/").lstrip("/")}
        if eng == "mongodb":
            d = {"engine": eng, "name": var, "source": "$" + var, "uri": mask_uri(u), "uriEnv": var}
        if eng == "redis" and s.scheme == "rediss":
            d["tls"] = True
        out.append(d)
    try:
        import boto3
        for prof in boto3.Session().available_profiles[:30]:
            out.append({"engine": "dynamodb", "name": f"DynamoDB · {prof}", "source": "~/.aws/config", "profile": prof})
    except Exception:  # noqa: BLE001 - no boto3, no profile
        pass
    return out


def make_handler(cfg, store, sessions):
    class Handler(BaseHTTPRequestHandler):
        server_version = "db-bridge/" + VERSION
        protocol_version = "HTTP/1.0"

        def log_message(self, fmt, *a):
            pass

        def origin_ok(self):
            return self.headers.get("Origin") in cfg["origins"]

        def host_ok(self):
            return self.headers.get("Host", "") in cfg["hosts"]

        def token_ok(self):
            return hmac.compare_digest(self.headers.get("Authorization", "").encode(), ("Bearer " + cfg["token"]).encode())

        def reply(self, code, obj):
            body = json.dumps(obj, default=str).encode()
            self.send_response(code)
            if self.origin_ok():
                self.send_header("Access-Control-Allow-Origin", self.headers["Origin"])
                self.send_header("Vary", "Origin")
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def fail(self, code, msg, **extra):
            self.reply(code, {"status": "Failure", "code": code, "message": scrub(str(msg))[:2000], **extra})

        def guard(self):
            if not self.host_ok():
                self.fail(403, "host not allowed")
            elif not self.origin_ok():
                self.fail(403, "origin not allowed (start the bridge with --origin for another page)")
            elif not self.token_ok():
                self.fail(401, "bad or missing bridge token")
            else:
                return True
            return False

        def do_OPTIONS(self):
            if not (self.host_ok() and self.origin_ok()):
                return self.fail(403, "origin not allowed")
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", self.headers["Origin"])
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST")
            self.send_header("Access-Control-Allow-Headers", "Authorization, Accept, Content-Type")
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.send_header("Access-Control-Max-Age", "600")
            self.end_headers()

        def do_GET(self):
            if not self.guard():
                return
            path = urlsplit(self.path).path
            if path == "/bridge":
                return self.reply(200, {**cfg["info"], "engines": [e.public() for e in ENGINES.values()],
                                        "open": sorted(sessions.open_)})
            if path == "/connections":
                return self.reply(200, {"connections": [store.public(c) for c in store.conns.values()]})
            if path == "/discover":
                return self.reply(200, {"suggestions": discover()})
            self.fail(404, "unknown path: GET /bridge, /connections, /discover; POST /connections/save|delete, /connect, /disconnect, /tree, /query, /explain, /browse, /edit, /relations, /native")

        def body(self):
            if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
                return self.fail(415, "Content-Type must be application/json")
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return self.fail(400, "bad Content-Length")
            if not 0 < length <= MAX_BODY:
                return self.fail(413, "bad body size")
            try:
                b = json.loads(self.rfile.read(length))
            except ValueError:
                return self.fail(400, "body is not JSON")
            if not isinstance(b, dict):
                return self.fail(400, "body must be an object")
            return b

        def gate_for(self, h, body):
            """Checks that the changes a request makes may run: --write, the connection not read-only, unlocked in
            the page, and confirmed (destructive ones by the connection's name)"""
            def gate(kinds, what):
                if all(k == "read" for k in kinds):
                    return
                if not cfg["info"]["write"]:
                    raise Denied("the bridge is read-only: restart it with --write to change data")
                if h["readOnly"]:
                    raise Denied("this connection is set to read-only")
                if not body.get("write"):
                    raise Denied("read-only mode: unlock writing in the page first")
                want = h["name"] if "destructive" in kinds else "write"
                if body.get("confirm") != want:
                    raise NeedConfirm("destructive" if "destructive" in kinds else "write", what)
            return gate

        def do_POST(self):
            if not self.guard():
                return
            path = urlsplit(self.path).path
            routes = ("/connections/save", "/connections/delete", "/connect", "/disconnect", "/tree", "/query", "/explain",
                      "/browse", "/edit", "/relations", "/native", "/refs")
            if path not in routes:
                return self.fail(404, "unknown path")
            body = self.body()
            if body is None:
                return
            cid = str(body.get("id") or "")
            if cid and not ID.match(cid):
                return self.fail(400, "bad connection id")
            try:
                if path == "/connections/save":
                    c = store.put(body)
                    sessions.close(c["id"])  # settings changed: reopen on next use
                    return self.reply(200, {"connection": store.public(c)})
                if path == "/connections/delete":
                    sessions.close(cid)
                    store.delete(cid)
                    return self.reply(200, {"ok": True})
                if path == "/disconnect":
                    sessions.close(cid)
                    return self.reply(200, {"ok": True})
                if path == "/connect":
                    if isinstance(body.get("conn"), dict):  # test a connection without saving it
                        t0 = time.time()
                        h = sessions.connect(cid, body["conn"], body.get("password") or None)
                        v = h.get("version", "")
                        sessions.drop(h)
                        return self.reply(200, {"version": v, "ms": int((time.time() - t0) * 1000), "test": True})
                    if body.get("password"):
                        store.session[cid] = str(body["password"])
                        sessions.close(cid)
                    h = sessions.get(cid)
                    return self.reply(200, {"version": h.get("version", ""), "engine": h["engine"].id, "db": h.get("db") or h["cfg"].get("database") or ""})
                h = sessions.get(cid)
                eng = h["engine"]
                with h["lock"]:
                    try:
                        out = self.dispatch(path, eng, h, body)
                    except (OSError, EOFError) as e:
                        # the server went away (restart, idle timeout): reconnect once, then give up
                        if path in ("/edit",) or body.get("write"):
                            raise
                        sessions.close(cid)
                        h2 = sessions.get(cid)
                        with h2["lock"]:
                            out = self.dispatch(path, eng, h2, body)
                        del e
                return self.reply(200, out)
            except NeedConfirm as e:
                return self.fail(409, str(e), confirm=e.kind, statements=e.what)
            except Denied as e:
                return self.fail(403, str(e), denied=True)
            except (ValueError, KeyError, TypeError) as e:
                return self.fail(400, e if not isinstance(e, KeyError) else f"missing {e}")
            except Exception as e:  # noqa: BLE001 - driver errors: their message
                name = type(e).__name__
                if name in ("OperationalError", "InterfaceError", "ServerSelectionTimeoutError", "ConnectionError", "ConnectionRefusedError",
                            "EndpointConnectionError", "TimeoutError", "AuthenticationError", "RuntimeError"):
                    sessions.close(cid)
                return self.fail(502, f"{name}: {e}", driver=name)

        def dispatch(self, path, eng, h, body):
            gate = self.gate_for(h, body)
            if path == "/tree":
                p = body.get("path") or []
                if not isinstance(p, list) or len(p) > 5:
                    raise ValueError("bad path")
                return {"nodes": eng.tree(h, [str(x) for x in p])}
            if path == "/query":
                return eng.query(h, body, gate)
            if path == "/explain":
                return eng.explain(h, body)
            if path == "/browse":
                if not isinstance(body.get("ref"), dict):
                    raise ValueError("ref must be an object")
                return eng.browse(h, body)
            if path == "/relations":
                return eng.relations(h, body)
            if path == "/refs":
                if not isinstance(body.get("ref"), dict) or not isinstance(body.get("row"), dict):
                    raise ValueError("ref and row must be objects")
                return eng.refs(h, body)
            if path == "/native":
                return eng.native(h, body, gate)
            if path == "/edit":
                if not isinstance(body.get("ref"), dict):
                    raise ValueError("ref must be an object")
                op = body.get("op")
                kind = "destructive" if op == "delete" else "write"
                gate([kind], [{"kind": kind, "verb": str(op).upper(), "text": json.dumps({"key": body.get("key"), "values": body.get("values"), "doc": body.get("doc")}, default=str)[:2000]}])
                r = eng.edit(h, body)
                print(f"{now()} write [{h['name']}] row {op} → {r.get('affected')} row(s)")
                return r
            raise ValueError("unknown path")

        def do_PUT(self):
            self.fail(405, "method not allowed")

        do_PATCH = do_DELETE = do_PUT

    return Handler


ARGS = None


def main():
    global ARGS
    sys.stdout.reconfigure(line_buffering=True, errors="replace")
    sys.stderr.reconfigure(errors="replace")
    ARGS = args = parse_args()
    if args.exit_on_stdin_eof:
        def watch():
            try:
                while sys.stdin.buffer.read(4096):
                    pass
            except (OSError, ValueError):
                pass
            os._exit(0)
        threading.Thread(target=watch, daemon=True).start()
    Keyring.load(args.no_keyring or args.no_store)
    store = Store(args.store, not args.no_store)
    sessions = Sessions(store)
    token = secrets.token_urlsafe(24)
    default_origins = set() if args.no_default_origin else {"https://duvoux.net", "https://www.duvoux.net"}
    origins = {*default_origins, *[o.rstrip("/") for o in args.origin]}
    if not origins:
        sys.exit("--no-default-origin: give the page that may use the bridge with --origin (e.g. http://localhost:4321)")
    where = "memory only (--no-store)" if args.no_store else args.store
    info = {"version": VERSION, "write": args.write, "maxRows": args.max_rows, "timeout": args.timeout, "store": where,
            "keychain": bool(Keyring.mod), "ssh": bool(shutil.which("ssh")),
            "ssm": bool(shutil.which("aws") and shutil.which("session-manager-plugin"))}
    cfg = {"token": token, "origins": origins, "info": info, "hosts": {f"127.0.0.1:{args.port}", f"localhost:{args.port}"}}
    try:
        server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(cfg, store, sessions))
    except OSError as e:
        sys.exit(f"port {args.port}: {e} (choose another one with --port)")
    server.daemon_threads = True
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    print(f"db-bridge {VERSION} — {'READ-WRITE (each change confirmed in the page)' if args.write else 'read-only'}")
    for e in ENGINES.values():
        print(f"  {'✓' if e.available() else '✗'} {e.label:<18}" + ("" if e.available() else f" pip3 install {e.pip}"))
    print(f"  tunnels: SSH {'✓' if info['ssh'] else '✗ (no ssh)'} · SSM {'✓' if info['ssm'] else '✗ (aws CLI + session-manager-plugin)'}")
    print(f"Connections: {where} ({len(store.conns)} saved) · passwords: {'OS keychain' if Keyring.mod else 'that file (mode 600)' if not args.no_store else 'memory'}")
    links = ([PAGE] if default_origins else []) + [f"{o}/db" for o in sorted(origins - default_origins)]
    for i, page in enumerate(links):
        print(f"{'Open:' if i == 0 else '  or:'} {page}#bridge=127.0.0.1:{args.port}&token={token}")
    print("Ctrl+C to stop.")
    try:
        server.serve_forever()
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        sessions.close_all()


if __name__ == "__main__":
    main()
