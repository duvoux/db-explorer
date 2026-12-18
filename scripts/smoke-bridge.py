#!/usr/bin/env python3
"""Start test of the bridge, run by the release workflow on every target before publishing.

    python3 scripts/smoke-bridge.py dist/db-bridge                        a built bridge
    python3 scripts/smoke-bridge.py public/db/db-bridge.py                the script, with this Python
    python3 scripts/smoke-bridge.py dist/db-bridge --expect postgres,mysql,mongodb,redis,dynamodb

It starts the bridge for real (read-only, nothing saved to disk, no keychain), reads the link it prints, then
checks over HTTP that it answers with the token, refuses without it and from another page's origin, and lists
which database drivers it has. With SQLite (no server needed) it opens a temporary database, reads its schema,
runs a query and checks that a change is refused. For every other engine whose driver is present, it connects
to a closed port of 127.0.0.1 and expects the driver's own connection error, not "driver missing": that proves
the driver really loads inside the built bridge. No database server is started or touched.

--expect lists the engines whose driver must be present (the release workflow passes those it installed).
"""
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request

sys.stdout.reconfigure(errors="replace")  # the bridge prints ✓ and —, a Windows code page may lack them
args = sys.argv[1:]
if not args:
    raise SystemExit(__doc__)
BRIDGE = os.path.abspath(args[0])
EXPECT = set()
if "--expect" in args:
    EXPECT = {e for e in args[args.index("--expect") + 1].split(",") if e}
ORIGIN = "https://duvoux.net"
procs = []


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


PORT = free_port()
CLOSED = free_port()  # nothing listens there: each driver must fail to connect on its own


def request(path, token=None, origin=ORIGIN, body=None, timeout=60):
    headers = {"Host": f"127.0.0.1:{PORT}", "Origin": origin, "Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def check(name, ok, detail=""):
    print(f"{'ok  ' if ok else 'FAIL'} {name}" + (f": {detail[:400]}" if detail and not ok else ""), flush=True)
    if not ok:
        raise SystemExit(1)


def start_bridge(env):
    cmd = [sys.executable, BRIDGE] if BRIDGE.endswith(".py") else [BRIDGE]
    cmd += ["--port", str(PORT), "--no-store", "--no-keyring"]
    p = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         encoding="utf-8", errors="replace")
    procs.append(p)
    out, token = [], None
    found = threading.Event()

    def read():
        nonlocal token
        for line in p.stdout:
            out.append(line.rstrip())
            print("  | " + line.rstrip(), flush=True)
            m = re.search(r"token=([\w-]+)", line)
            if m and not token:
                token = m[1]
                found.set()
        found.set()

    threading.Thread(target=read, daemon=True).start()
    found.wait(120)
    check("bridge printed its link with a token", bool(token), "\n".join(out))
    return token


def main():
    tmp = tempfile.mkdtemp()
    env = dict(os.environ)
    # never the machine's own AWS profiles, Postgres or MySQL settings
    env.update(AWS_ACCESS_KEY_ID="testing", AWS_SECRET_ACCESS_KEY="testing", AWS_DEFAULT_REGION="eu-west-3",
               AWS_EC2_METADATA_DISABLED="true", AWS_CONFIG_FILE=os.devnull, AWS_SHARED_CREDENTIALS_FILE=os.devnull,
               PGPASSFILE=os.devnull, MYSQL_HOME=tmp)
    for v in ("AWS_PROFILE", "PGHOST", "PGDATABASE", "PGUSER", "PGPASSWORD", "MYSQL_PWD", "REDISCLI_AUTH",
              "DATABASE_URL", "MONGODB_URI", "MONGO_URL", "REDIS_URL", "MYSQL_URL", "POSTGRES_URL"):
        env.pop(v, None)
    token = start_bridge(env)

    code, body = request("/bridge", token)
    check("GET /bridge answers with the token", code == 200, f"{code} {body}")
    info = json.loads(body)
    check("the bridge is read-only by default", info.get("write") is False, body)
    engines = {e["id"]: e for e in info.get("engines", [])}
    print("drivers:", flush=True)
    for e in engines.values():
        print(f"  {'present' if e['available'] else 'missing'}  {e['label']}" +
              ("" if e["available"] else f"  (pip install {e['pip']})"), flush=True)
    missing = sorted(x for x in EXPECT if not engines.get(x, {}).get("available"))
    check("every expected driver is present", not missing, ", ".join(missing))

    code, body = request("/bridge")
    check("refused without the token", code == 401, f"{code} {body}")
    code, body = request("/bridge", token, origin="https://evil.example")
    check("refused from another origin", code == 403, f"{code} {body}")

    # SQLite: a real database, no server
    path = os.path.join(tmp, "smoke.db")
    db = sqlite3.connect(path)
    db.executescript("CREATE TABLE fruit (id INTEGER PRIMARY KEY, name TEXT NOT NULL, n INTEGER);"
                     "INSERT INTO fruit (name, n) VALUES ('apple', 3), ('pear', 5), ('plum', 8);")
    db.commit()
    db.close()
    code, body = request("/connections/save", token, body={"conn": {"engine": "sqlite", "name": "smoke", "path": path}})
    check("a SQLite connection is saved (in memory)", code == 200, f"{code} {body}")
    cid = json.loads(body)["connection"]["id"]
    code, body = request("/connect", token, body={"id": cid})
    check("SQLite opens", code == 200 and "SQLite" in body, f"{code} {body}")
    code, body = request("/tree", token, body={"id": cid, "path": []})
    check("the schema tree lists the table", code == 200 and '"fruit"' in body, f"{code} {body}")
    code, body = request("/query", token, body={"id": cid, "text": "SELECT name, n FROM fruit WHERE n > 4 ORDER BY n"})
    rows = json.loads(body)["results"][0].get("rows") if code == 200 else None
    check("a SELECT returns its rows", rows == [["pear", 5], ["plum", 8]], f"{code} {body}")
    code, body = request("/query", token, body={"id": cid, "text": "DELETE FROM fruit"})
    check("a change is refused without --write", code == 403, f"{code} {body}")
    db = sqlite3.connect(path)
    check("the database is unchanged", db.execute("SELECT count(*) FROM fruit").fetchone()[0] == 3)
    db.close()

    # Every other driver present: its own connection error on a closed port proves it loads
    probes = {
        "postgres": {"host": "127.0.0.1", "port": CLOSED, "user": "smoke", "database": "smoke"},
        "mysql": {"host": "127.0.0.1", "port": CLOSED, "user": "smoke"},
        "redis": {"host": "127.0.0.1", "port": CLOSED},
        "mongodb": {"host": "127.0.0.1", "port": CLOSED},
        "dynamodb": {"region": "eu-west-3", "endpoint": f"http://127.0.0.1:{CLOSED}"},
    }
    for eid, conn in probes.items():
        e = engines.get(eid)
        if not e or not e["available"]:
            continue
        code, body = request("/connect", token, body={"conn": {"engine": eid, "name": "probe", **conn}}, timeout=90)
        msg = json.loads(body).get("message", "") if body.startswith("{") else body
        check(f"{e['label']}: the driver loads and reports its own connection error",
              code == 502 and "driver missing" not in msg, f"{code} {body}")
        print(f"       {msg[:140]}", flush=True)
    print("smoke test passed", flush=True)


try:
    main()
finally:
    for p in procs:
        p.terminate()
    for p in procs:
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            p.kill()
