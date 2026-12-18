# db-explorer

A database client that runs in your browser and talks to your databases through a small local bridge. This
is the code behind [duvoux.net/db](https://duvoux.net/db). It is published so you can read it, build it and
run it yourself.

## Engines

| Engine | Driver the bridge loads | In the desktop app and the standalone bridge |
|---|---|---|
| PostgreSQL | [psycopg 3](https://www.psycopg.org/) (`psycopg[binary]`, libpq inside), or psycopg2 | yes, except Windows ARM (no build of `psycopg-binary` there) |
| MySQL / MariaDB | [PyMySQL](https://github.com/PyMySQL/PyMySQL) | yes |
| SQLite | `sqlite3`, part of Python | yes |
| MongoDB | [PyMongo](https://github.com/mongodb/mongo-python-driver) | yes |
| DynamoDB | [boto3](https://github.com/boto/boto3), with your AWS profiles | yes |
| Redis / Valkey | [redis-py](https://github.com/redis/redis-py) | yes |

Every driver is optional: the bridge loads those installed and the page says what is missing. The release
workflow installs each one on each target and starts the built bridge for real; its log lists the drivers
present in that build.

## What it does

- **Connections**: a connection manager. Passwords are typed in the page once and kept by the bridge only
  (your OS keychain if the `keyring` package is installed, otherwise `~/.config/db-explorer/connections.json`,
  mode 600), or read where your tools already keep them: `~/.pgpass`, `~/.my.cnf`, `PGPASSWORD`, `MYSQL_PWD`,
  `REDISCLI_AUTH`, `DATABASE_URL`… The page never gets them back. SSH tunnels (your `ssh` client) and AWS SSM
  port forwarding when the database is not reachable directly.
- **Schema tree**: databases, schemas, tables, views, columns, indexes, foreign keys; MongoDB collections with
  the types of their fields; Redis keys grouped by prefix.
- **Editor** with highlighting and completion of tables and columns.
- **Results**: paged, sortable, as a table or as documents, exported to CSV or JSON.
- **EXPLAIN** and EXPLAIN ANALYZE, with the plan.
- **Native requests**: MongoDB `find` and `aggregate`; DynamoDB Query, Scan (with the RCUs consumed and an
  estimate before it runs) and PartiQL.
- **Relations**: the foreign keys as a graph.
- **Read-only by default.** With `--write`, rows and documents can be edited once the page is unlocked, each
  write confirmed; destructive ones (DROP, TRUNCATE, DELETE or UPDATE without WHERE, FLUSHDB…) by typing the
  connection's name.

## Desktop app

**DB Explorer** is the same client in its own window, with the bridge and its drivers inside: no Python, no
`pip install`, no terminal, no link to copy. Download it from the
[latest release](https://github.com/duvoux/db-explorer/releases/latest):

| System | File |
|---|---|
| macOS (Apple Silicon / Intel) | `db-explorer-macos-arm64.dmg` / `db-explorer-macos-amd64.dmg` |
| Windows (x64 / ARM) | `db-explorer-windows-amd64-setup.exe` / `db-explorer-windows-arm64-setup.exe` |
| Linux (x64) | `db-explorer-linux-amd64.deb` or `db-explorer-linux-amd64.AppImage` |
| Linux (ARM) | `db-explorer-linux-arm64.deb` |

It starts the bridge on a free port of 127.0.0.1 and opens the client already connected, read-only. Options
on the app's command line go to the bridge:

```bash
open -a "DB Explorer" --args --write                 # macOS
"DB Explorer.exe" --write --max-rows 5000             # Windows
db-explorer --no-store                                # Linux: keep connections and passwords in memory only
```

The page gets no access to the app's native side (no Tauri permission): it talks to the bridge over HTTP like
in a browser, and the bridge accepts only the app's origin. The bridge stops when the app quits, even after a
crash. Saved connections are shared with the bridge script (`~/.config/db-explorer/`). The app does not carry
the `keyring` package: its passwords go to that file, mode 600.

The app is not signed. On macOS, after copying it to Applications: `xattr -cr "/Applications/DB Explorer.app"`
(or right click → Open). On Windows, SmartScreen asks once: More info → Run anyway. The code is in
[src-tauri/](src-tauri/).

## Run it

You need Python 3.8+, and the drivers of the engines you use (SQLite needs none):

```bash
pip3 install "psycopg[binary]" pymysql pymongo redis boto3      # the ones you need
pip3 install keyring                                            # optional: passwords in your OS keychain
python3 public/db/db-bridge.py                                  # read-only
python3 public/db/db-bridge.py --write                          # changes allowed, each one confirmed
python3 public/db/db-bridge.py --help
```

The bridge prints a link with a one-time token. Open it and the page connects.

### Standalone executable, no Python to install

Each [release](https://github.com/duvoux/db-explorer/releases/latest) has the bridge as a single file (Python
and the drivers inside) for Linux, macOS and Windows, on amd64 and arm64: `db-bridge-<system>-<arch>`. It takes
the same options as the script. Each one is built by [the release workflow](.github/workflows/release.yml)
from this repository and started for real on its system before release
([scripts/smoke-bridge.py](scripts/smoke-bridge.py)).

```bash
chmod +x db-bridge-macos-arm64 && ./db-bridge-macos-arm64 --help
sha256sum -c SHA256SUMS --ignore-missing                       # from the same release
gh attestation verify db-bridge-macos-arm64 --repo duvoux/db-explorer
```

The files are not signed. On macOS, run `xattr -d com.apple.quarantine <file>` first (or right click → Open).
On Windows, SmartScreen asks once: More info → Run anyway.

### Your own build of the page, without duvoux.net

```bash
npm install
npm run build && npm run preview                     # serves the page on http://localhost:4321
python3 public/db/db-bridge.py --no-default-origin --origin http://localhost:4321
```

`--no-default-origin` makes the bridge refuse https://duvoux.net, so only your build can use it. It prints a
link to `http://localhost:4321/db#bridge=…`. The paths are the same as on duvoux.net: `/db` in French,
`/en/db` in English, `/es/db` in Spanish, and `/en/db/securite` for the security model.

### Check that the bridge is the one served by duvoux.net

```bash
curl -s https://duvoux.net/db/db-bridge.py | shasum -a 256
shasum -a 256 public/db/db-bridge.py        # also in SHA256SUMS
```

The page at duvoux.net/db shows the start of the same fingerprint, and
[its security page](https://duvoux.net/en/db/securite) shows all of it.

### Test the bridge

```bash
python3 scripts/smoke-bridge.py public/db/db-bridge.py         # or a built bridge: dist/db-bridge
```

It starts the bridge read-only with nothing saved to disk, checks the token and origin guards, opens a
temporary SQLite database, runs a query, checks that a change is refused, and for every other driver present
connects to a closed local port to check that the driver loads. No database server is needed or touched.

## Security

See [SECURITY.md](SECURITY.md) for the threat model: what the bridge allows, what it refuses in read-only
mode, where passwords go, and what duvoux.net can and cannot see.

## Layout

| Path | What |
|---|---|
| `public/db/db-bridge.py` | The bridge: a single file, Python standard library plus the optional drivers |
| `src/components/DbExplorer.astro` | The page: bridge connection, connection manager, tree, editor, results |
| `src/components/DbSecurity.astro` | The security page (`/db/securite`), with the bridge's SHA-256 computed at build time |
| `src/lib/db.ts` | Bridge client, CSV / JSON export |
| `src/lib/dbEditor.ts` | Editor: highlighting and completion |
| `src/lib/dbGrid.ts` | Result grid and row editing |
| `src/lib/dbGraph.ts` | Foreign key graph |
| `src/lib/dbText.ts` | The page's text in French, English and Spanish |
| `src-tauri/` | The desktop app |
| `scripts/smoke-bridge.py` | Start test of the bridge, run on every target before release |

On duvoux.net the same files sit inside the site, which is a private repository. They are copied here byte for
byte, so `public/db/db-bridge.py` has the same SHA-256 as the one the site serves. The other explorers of the
same site are at [duvoux/k8s-explorer](https://github.com/duvoux/k8s-explorer) and
[duvoux/aws-explorer](https://github.com/duvoux/aws-explorer).

## Status

This is a personal project, tested on personal databases. Its only automated test is the bridge's smoke test.
Issues and pull requests are welcome.

## License

MIT. See [LICENSE](LICENSE). The drivers bundled in the desktop app and the standalone bridge keep their own
licenses: see [NOTICE](NOTICE).
