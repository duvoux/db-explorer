# Security model

The page runs in your browser. The bridge runs on your machine and connects to **your** databases with the
database users and passwords **you** give it. This file describes what each part can do, what it refuses, and
what you trust when you use it.

## Who talks to whom

```
browser (page from duvoux.net, your own build, or the desktop app's window)
   │  HTTP to 127.0.0.1 only, Bearer token
   ▼
db-bridge.py (127.0.0.1:8795)
   │  psycopg · PyMySQL · sqlite3 · PyMongo · boto3 · redis-py
   │  directly, or through an SSH tunnel (ssh -L) or an AWS SSM port forwarding session it opens
   ▼
your databases
```

Nothing goes through duvoux.net. The site serves static files only (HTML, JS, CSS, the bridge script). It
never receives your data, your queries, your passwords or the bridge token.

## The bridge's guards

| Guard | Detail |
|---|---|
| Loopback only | It listens on 127.0.0.1 and answers only `Host: 127.0.0.1` or `localhost`. That blocks DNS rebinding. |
| One page origin | CORS answers only https://duvoux.net, plus each `--origin` you add. `--no-default-origin` drops duvoux.net. Other origins get a 403. The desktop app starts its bridge with `--no-default-origin` and only its own origin. |
| Token | A random token (`secrets.token_urlsafe(24)`) is printed at start and checked on every request with a constant-time comparison. The link carries it in the URL fragment (`#bridge=…&token=…`), which browsers never send to a server. The page keeps it in `sessionStorage` for the tab, then removes it from the address bar. |
| Read-only by default | PostgreSQL and MySQL / MariaDB run in read-only transactions, and each statement is checked: only `SELECT`, `WITH`, `SHOW`, `EXPLAIN`, `DESCRIBE`, `VALUES` and read `PRAGMA`s pass. SQLite files are opened read-only (`mode=ro`). MongoDB: `find`, `aggregate` without `$out` or `$merge`, counts, `distinct`, explain. DynamoDB: Query, Scan, PartiQL `SELECT`, Describe. Redis: read commands only. Writing functions hidden in a `SELECT` (`nextval`, `setval`, `pg_terminate_backend`, `lo_import`…) count as writes. |
| Limits | Every statement has a time limit (`--timeout`, 30 s by default) and a row limit (`--max-rows`, 1000 by default). Request bodies are capped at 4 MiB. |
| `--write` | Makes changes possible. The page must still be unlocked (per connection, locked each time it opens) and each change confirmed in a dialog listing it. A connection marked read-only stays so. |
| Destructive changes | `DROP`, `TRUNCATE`, `ALTER … DROP`, `DELETE` or `UPDATE` without `WHERE`, `deleteMany({})`, `drop`, `FLUSHDB`, `FLUSHALL`, Redis admin commands, deleting rows or documents: you type the connection's name again, and the bridge checks it. |
| Row editing | Only for a table with a primary key (or an `_id`, a DynamoDB key, a Redis key). Each change targets exactly one row, and the bridge rolls back if the statement touches zero or several. |
| Never | Redis commands that stop the server, change its replication or block the connection (`SHUTDOWN`, `DEBUG`, `MONITOR`, `SUBSCRIBE`, `SYNC`, `REPLICAOF`, `FAILOVER`, blocking pops, `MULTI` / `EXEC`, `AUTH`, `SELECT`). |

## Secrets stay on your machine

- A password typed in the page goes to the bridge and nowhere else. The page never reads it back: it only
  knows that a password is known, and where it comes from.
- The bridge keeps passwords in your OS keychain if the Python `keyring` package is installed, otherwise in
  `~/.config/db-explorer/connections.json` (mode 600, in a directory of mode 700). With "remember" unticked,
  they stay in the bridge's memory for its session; `--no-store` writes nothing to disk. The desktop app and
  the standalone bridge do not carry `keyring`: they use the file.
- The bridge also reads the sources your tools already use: `~/.pgpass`, the `PG*` variables and `PGPASSWORD`,
  `~/.my.cnf` and `MYSQL_PWD`, `REDISCLI_AUTH`, `DATABASE_URL`, `MONGODB_URI`, an environment variable you
  name, and your AWS profiles for DynamoDB. "Detect" only reads these files and variables (names, hosts and
  users, never a password): no port is probed.
- Nothing is logged but the connection names and, for changes, the statement's verb and row count: never a
  password, a value or a query. Passwords and URIs are masked in error messages.

## Tunnels

- SSH: the bridge runs `ssh -N -L` on a free local port, with your SSH configuration and agent, in batch mode
  (no password prompt).
- SSM: `aws ssm start-session` with the `AWS-StartPortForwardingSessionToRemoteHost` document, your profile
  and your permissions. The Session Manager plugin must be installed.
- Tunnels close when the connection is closed or the bridge stops.

## What you trust

1. **The database user you give.** The bridge can never do more than it allows. A read-only user
   (`GRANT SELECT`, a read role, an IAM policy limited to `dynamodb:Query`, `Scan` and `DescribeTable`) adds a
   second barrier.
2. **The page you open.** A page whose origin the bridge accepts can use the bridge, within the options you
   gave it. The /db pages are static files on S3 behind CloudFront: no server-side code generates them. Changing
   them would take write access to the AWS account that hosts them, or a malicious npm dependency at build
   time. A modified page could then read what your bridge exposes, and change data if you passed `--write`.
   To remove that risk entirely, build the page from this repository and run the bridge with
   `--no-default-origin --origin http://localhost:4321`, or use the desktop app, whose page is built from this
   repository and whose bridge accepts no other origin.
3. **The bridge script.** It is one readable file, using the Python standard library plus the drivers you
   install. Check that the one you run matches this repository:
   `curl -s https://duvoux.net/db/db-bridge.py | shasum -a 256` against `SHA256SUMS`. The standalone builds
   and the desktop app come with build provenance attestations
   (`gh attestation verify <file> --repo duvoux/db-explorer`).

## What costs money

DynamoDB bills reads. The page shows the RCUs each Query or Scan consumed, and its estimate computes the cost
of a full Scan from the table size (DescribeTable, free) before you run it. Browsing a table reads one page at
a time. With DynamoDB Local, nothing is billed.

## Outbound calls

- The bridge connects only to the databases you configure, to the AWS endpoints for DynamoDB (or the endpoint
  you give, such as DynamoDB Local), and through the tunnels you ask for.
- In the browser, the page connects only to its own origin and to the loopback. The Content-Security-Policy on
  duvoux.net/db says so.

## What duvoux.net sees

- The standard CloudFront access logs: your IP address, user agent, and the paths you load (never the
  `#fragment`). They feed a private traffic statistics page.
- There is no analytics script, no cookie and no tracker on /db.
- duvoux.net loads its fonts from Google Fonts. A build from this repository doesn't: they are part of it.

## Reporting a problem

Open an issue, or for anything sensitive write to contact@duvoux.net.
