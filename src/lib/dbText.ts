// /db: the page's texts in the three site languages (the connection help itself is in DbExplorer.astro)

import type { GridText } from './dbGrid';

export type Lang = 'fr' | 'en' | 'es';

export interface DbText {
  unreachable: string; badToken: string; ro: string; rw: string; store: string; keychain: string;
  lock: string; unlock: string; lockHint: string; noWrite: string; connRo: string;
  conns: string; add: string; discover: string; noConns: string; suggestions: string; none: string; missing: (pip: string) => string;
  editConn: string; open: string; close: string; opened: string;
  db: string; schema: string; tree: string; loading: string; empty: string; browse: string; toEditor: string;
  run: string; explain: string; analyze: string; limit: string; history: string; clear: string; running: string;
  rows: (n: number) => string; truncated: string; affected: (n: number) => string; rcu: (n: number) => string; scanned: (n: number) => string;
  estimate: (e: { fullScanRcu: number; pageRcu: number; items: number; bytes: string; avg: number }) => string;
  csv: string; json: string; pending: (n: number) => string; apply: string; discard: string; addRow: string;
  confirmWrite: string; confirmDestr: string; typeName: (n: string) => string; cancel: string; ok: string;
  denied: string; unlockFirst: string; applied: (n: number) => string; failed: string;
  rel: string; query: string; noFk: (n: number) => string; relHelp: string;
  ph: Record<'sql' | 'mongo' | 'redis' | 'partiql', string>;
  ddb: { mode: string; query: string; scan: string; partiql: string; table: string; index: string; base: string; pk: string; sk: string; any: string;
    filter: string; filterPh: string; names: string; values: string; consistent: string; desc: string; estimate: string; run: string; next: string; gsiNoConsistent: string };
  doc: { title: string; newTitle: string; save: string; bad: string };
  src: Record<string, string>;
  f: Record<string, string>;
  tunnel: { none: string; ssh: string; ssm: string; sshNote: string; ssmNote: string; noSsh: string; noSsm: string };
  remember: (k: boolean) => string; forget: string; pwKnown: (src: string) => string; save: string; test: string; del: string; delAsk: (n: string) => string;
  testOk: (v: string, ms: number) => string; savedOk: string; readOnlyConn: string; envVar: string; color: string;
  keyType: (t: string, ttl: number, n: number) => string;
  grid: GridText;
  copied: string; copy: string; plan: string;
  demoBadge: string; demoMode: string; demoRo: string; quitDemo: string;
  back: string; follow: string; refsBtn: string; refsTitle: string; refsNone: string; refsCost: string; filtered: string;
  g2d: string; g3d: string; gSphere: string; g3dHelp: string; openTable: string;
}

export const TEXT: Record<Lang, DbText> = {
  fr: {
    demoBadge: 'démo', demoMode: 'base d’exemple dans votre navigateur (SQLite), lecture seule', demoRo: 'La démo est en lecture seule : seules les lectures (SELECT, WITH, EXPLAIN…) sont acceptées.', quitDemo: 'Quitter la démo',
    back: '← retour', follow: 'ouvrir la ligne référencée', refsBtn: 'lignes qui pointent vers celle-ci', refsTitle: 'Référencée par', refsNone: 'aucune ligne ne pointe vers celle-ci', refsCost: 'DynamoDB : seuls les index secondaires (GSI) sont interrogés, jamais de Scan', filtered: 'filtre',
    g2d: 'graphe 2D', g3d: '3D', gSphere: 'sphère', g3dHelp: 'une plateforme par table, sa capsule d’autant plus haute que la table a de lignes, un flux par clé étrangère ; cliquez une table pour l’ouvrir', openTable: 'ouvrir la table →',
    unreachable: 'Pont injoignable sur {a} : est-il lancé ? (et l’accès au réseau local est-il autorisé dans le navigateur ?)',
    badToken: 'Jeton refusé par le pont : relancez-le et ouvrez le nouveau lien.', ro: 'lecture seule', rw: 'écriture possible (--write)',
    store: 'connexions :', keychain: 'mots de passe dans le trousseau du système',
    lock: '🔒 lecture seule', unlock: '🔓 écriture', lockHint: 'Lecture seule par défaut : déverrouillez pour modifier des données (chaque écriture est confirmée).',
    noWrite: 'le pont tourne sans --write', connRo: 'connexion réglée en lecture seule',
    conns: 'Connexions', add: '+ nouvelle', discover: '⌕ détecter', noConns: 'Aucune connexion : ajoutez-en une, ou détectez celles de ~/.pgpass, ~/.my.cnf, des variables d’environnement et des profils AWS.',
    suggestions: 'Trouvées sur votre machine (sans mot de passe) :', none: 'rien trouvé', missing: (p) => `pilote absent : pip3 install ${p}`,
    editConn: 'modifier', open: 'ouvrir', close: 'fermer', opened: 'ouverte',
    db: 'base', schema: 'schéma', tree: 'Schéma', loading: 'chargement…', empty: '(vide)', browse: 'parcourir', toEditor: 'dans l’éditeur',
    run: '▶ exécuter', explain: 'EXPLAIN', analyze: 'EXPLAIN ANALYZE', limit: 'max lignes', history: 'historique', clear: 'effacer', running: 'exécution…',
    rows: (n) => `${n} ligne(s)`, truncated: 'tronqué (limite atteinte)', affected: (n) => `${n} ligne(s) modifiée(s)`, rcu: (n) => `${n} RCU consommées`, scanned: (n) => `${n} lus`,
    estimate: (e) => `estimation : scan complet ≈ ${e.fullScanRcu} RCU (${e.items} éléments, ${e.bytes}, ${e.avg} o en moyenne) · cette page ≈ ${e.pageRcu} RCU`,
    csv: '⇩ CSV', json: '⇩ JSON', pending: (n) => `${n} modification(s) en attente`, apply: 'appliquer…', discard: 'annuler', addRow: '+ ligne',
    confirmWrite: 'Confirmer l’écriture', confirmDestr: 'Opération destructrice', typeName: (n) => `Tapez le nom de la connexion (${n}) pour confirmer :`, cancel: 'annuler', ok: 'exécuter',
    denied: 'refusé par le pont', unlockFirst: 'Cette requête modifie des données : déverrouillez l’écriture (🔒) d’abord.', applied: (n) => `${n} modification(s) appliquée(s)`, failed: 'échec',
    rel: '⇄ relations', query: '⌨ requête', noFk: (n) => `${n} table(s), aucune clé étrangère.`, relHelp: 'Flèche : table qui référence → table référencée. Glisser une table pour la déplacer, le fond pour se déplacer, molette pour zoomer, clic pour parcourir la table.',
    ph: {
      sql: 'SELECT * FROM … WHERE … LIMIT 100;   (Ctrl/⌘+Entrée : exécuter · Ctrl+Espace : compléter · sélection : n’exécute qu’elle)',
      mongo: 'db.users.find({ age: { $gt: 30 } }, { name: 1 }).sort({ age: -1 }).limit(20)\ndb.orders.aggregate([{ $group: { _id: "$status", n: { $sum: 1 } } }])',
      redis: 'GET clé\nHGETALL user:1\nSCAN 0 MATCH session:* COUNT 100   (une commande par ligne)',
      partiql: 'SELECT * FROM "Table" WHERE pk = \'valeur\'   (PartiQL ; ou passez en Query / Scan)',
    },
    ddb: { mode: 'mode', query: 'Query', scan: 'Scan', partiql: 'PartiQL', table: 'table', index: 'index', base: '(table)', pk: 'clé de partition', sk: 'clé de tri', any: '(toutes)',
      filter: 'filtre', filterPh: '#s = :s AND #t > :t', names: 'noms (#)', values: 'valeurs (:)', consistent: 'lecture cohérente (×2 RCU)', desc: 'ordre décroissant', estimate: '≈ estimer', run: '▶ lancer', next: 'page suivante', gsiNoConsistent: 'pas de lecture cohérente sur un GSI' },
    doc: { title: 'Modifier le document', newTitle: 'Nouveau document', save: 'garder (à appliquer)', bad: 'JSON invalide :' },
    src: { session: 'saisi pour cette session du pont', keychain: 'dans le trousseau', saved: 'enregistré par le pont', pgpass: 'lu dans ~/.pgpass', mycnf: 'lu dans ~/.my.cnf', env: 'variable' },
    f: { name: 'nom', engine: 'moteur', host: 'hôte', port: 'port', user: 'utilisateur', password: 'mot de passe', database: 'base', path: 'fichier SQLite', uri: 'URI (mongodb+srv://…)', sslmode: 'sslmode', tls: 'TLS', authSource: 'authSource', profile: 'profil AWS', region: 'région', endpoint: 'endpoint (ex. http://localhost:8000 pour DynamoDB Local)', tunnel: 'tunnel' },
    tunnel: { none: 'aucun', ssh: 'SSH (ssh -L)', ssm: 'AWS SSM', sshNote: 'votre client ssh, avec vos clés ou votre agent (pas de mot de passe)', ssmNote: 'aws ssm start-session vers l’hôte de la base, via une instance', noSsh: 'ssh absent', noSsm: 'AWS CLI ou session-manager-plugin absent' },
    remember: (k) => `le retenir (${k ? 'trousseau du système' : 'fichier du pont, mode 600'})`, forget: 'oublier le mot de passe', pwKnown: (s) => `mot de passe connu : ${s} — laissez vide pour le garder`,
    save: 'enregistrer', test: 'tester', del: 'supprimer', delAsk: (n) => `Supprimer la connexion « ${n} » ?`, testOk: (v, ms) => `✓ ${v} (${ms} ms)`, savedOk: 'enregistrée', readOnlyConn: 'toujours en lecture seule (production…)', envVar: 'ou variable d’environnement du mot de passe', color: 'couleur',
    keyType: (t, ttl, n) => `${t} · ${n} élément(s) · ${ttl < 0 ? 'sans expiration' : `expire dans ${ttl} s`}`,
    grid: { page: (a, b, n) => `${a}–${b} / ${n}`, prev: 'préc.', next: 'suiv.', nul: 'NULL', grid: 'grille', docs: 'documents', edit: 'modifier', del: 'supprimer', undel: 'garder', empty: 'aucune ligne', sortHint: 'clic : trier', more: 'suite' },
    copied: 'copié', copy: 'copier', plan: 'plan (JSON)',
  },
  en: {
    demoBadge: 'demo', demoMode: 'sample database in your browser (SQLite), read-only', demoRo: 'The demo is read-only: only reads (SELECT, WITH, EXPLAIN…) are accepted.', quitDemo: 'Leave the demo',
    back: '← back', follow: 'open the referenced row', refsBtn: 'rows pointing to this one', refsTitle: 'Referenced by', refsNone: 'no row points to this one', refsCost: 'DynamoDB: only secondary indexes (GSI) are queried, never a Scan', filtered: 'filter',
    g2d: '2D graph', g3d: '3D', gSphere: 'sphere', g3dHelp: 'one platform per table, its capsule taller as the table has more rows, one flow per foreign key; click a table to open it', openTable: 'open the table →',
    unreachable: 'Bridge unreachable on {a}: is it running? (and is local network access allowed in the browser?)',
    badToken: 'Token refused by the bridge: restart it and open the new link.', ro: 'read-only', rw: 'writes possible (--write)',
    store: 'connections:', keychain: 'passwords in the system keychain',
    lock: '🔒 read-only', unlock: '🔓 write', lockHint: 'Read-only by default: unlock to change data (every write is confirmed).',
    noWrite: 'the bridge runs without --write', connRo: 'connection set to read-only',
    conns: 'Connections', add: '+ new', discover: '⌕ detect', noConns: 'No connection yet: add one, or detect those of ~/.pgpass, ~/.my.cnf, environment variables and AWS profiles.',
    suggestions: 'Found on your machine (without passwords):', none: 'nothing found', missing: (p) => `driver missing: pip3 install ${p}`,
    editConn: 'edit', open: 'open', close: 'close', opened: 'open',
    db: 'database', schema: 'schema', tree: 'Schema', loading: 'loading…', empty: '(empty)', browse: 'browse', toEditor: 'to the editor',
    run: '▶ run', explain: 'EXPLAIN', analyze: 'EXPLAIN ANALYZE', limit: 'max rows', history: 'history', clear: 'clear', running: 'running…',
    rows: (n) => `${n} row(s)`, truncated: 'truncated (limit reached)', affected: (n) => `${n} row(s) changed`, rcu: (n) => `${n} RCU consumed`, scanned: (n) => `${n} read`,
    estimate: (e) => `estimate: full scan ≈ ${e.fullScanRcu} RCU (${e.items} items, ${e.bytes}, ${e.avg} B on average) · this page ≈ ${e.pageRcu} RCU`,
    csv: '⇩ CSV', json: '⇩ JSON', pending: (n) => `${n} pending change(s)`, apply: 'apply…', discard: 'discard', addRow: '+ row',
    confirmWrite: 'Confirm the write', confirmDestr: 'Destructive operation', typeName: (n) => `Type the connection’s name (${n}) to confirm:`, cancel: 'cancel', ok: 'run',
    denied: 'refused by the bridge', unlockFirst: 'This request changes data: unlock writing (🔒) first.', applied: (n) => `${n} change(s) applied`, failed: 'failed',
    rel: '⇄ relations', query: '⌨ query', noFk: (n) => `${n} table(s), no foreign key.`, relHelp: 'Arrow: referencing table → referenced table. Drag a table to move it, the background to pan, wheel to zoom, click to browse the table.',
    ph: {
      sql: 'SELECT * FROM … WHERE … LIMIT 100;   (Ctrl/⌘+Enter: run · Ctrl+Space: complete · a selection runs alone)',
      mongo: 'db.users.find({ age: { $gt: 30 } }, { name: 1 }).sort({ age: -1 }).limit(20)\ndb.orders.aggregate([{ $group: { _id: "$status", n: { $sum: 1 } } }])',
      redis: 'GET key\nHGETALL user:1\nSCAN 0 MATCH session:* COUNT 100   (one command per line)',
      partiql: 'SELECT * FROM "Table" WHERE pk = \'value\'   (PartiQL; or switch to Query / Scan)',
    },
    ddb: { mode: 'mode', query: 'Query', scan: 'Scan', partiql: 'PartiQL', table: 'table', index: 'index', base: '(table)', pk: 'partition key', sk: 'sort key', any: '(any)',
      filter: 'filter', filterPh: '#s = :s AND #t > :t', names: 'names (#)', values: 'values (:)', consistent: 'consistent read (×2 RCU)', desc: 'descending', estimate: '≈ estimate', run: '▶ run', next: 'next page', gsiNoConsistent: 'no consistent read on a GSI' },
    doc: { title: 'Edit the document', newTitle: 'New document', save: 'keep (to apply)', bad: 'invalid JSON:' },
    src: { session: 'typed for this bridge session', keychain: 'in the keychain', saved: 'saved by the bridge', pgpass: 'read from ~/.pgpass', mycnf: 'read from ~/.my.cnf', env: 'variable' },
    f: { name: 'name', engine: 'engine', host: 'host', port: 'port', user: 'user', password: 'password', database: 'database', path: 'SQLite file', uri: 'URI (mongodb+srv://…)', sslmode: 'sslmode', tls: 'TLS', authSource: 'authSource', profile: 'AWS profile', region: 'region', endpoint: 'endpoint (e.g. http://localhost:8000 for DynamoDB Local)', tunnel: 'tunnel' },
    tunnel: { none: 'none', ssh: 'SSH (ssh -L)', ssm: 'AWS SSM', sshNote: 'your ssh client, with your keys or agent (no password)', ssmNote: 'aws ssm start-session to the database host, through an instance', noSsh: 'no ssh', noSsm: 'no AWS CLI or session-manager-plugin' },
    remember: (k) => `remember it (${k ? 'system keychain' : 'bridge file, mode 600'})`, forget: 'forget the password', pwKnown: (s) => `password known: ${s} — leave empty to keep it`,
    save: 'save', test: 'test', del: 'delete', delAsk: (n) => `Delete the connection “${n}”?`, testOk: (v, ms) => `✓ ${v} (${ms} ms)`, savedOk: 'saved', readOnlyConn: 'always read-only (production…)', envVar: 'or the password’s environment variable', color: 'colour',
    keyType: (t, ttl, n) => `${t} · ${n} item(s) · ${ttl < 0 ? 'no expiry' : `expires in ${ttl} s`}`,
    grid: { page: (a, b, n) => `${a}–${b} / ${n}`, prev: 'prev', next: 'next', nul: 'NULL', grid: 'grid', docs: 'documents', edit: 'edit', del: 'delete', undel: 'keep', empty: 'no row', sortHint: 'click: sort', more: 'more' },
    copied: 'copied', copy: 'copy', plan: 'plan (JSON)',
  },
  es: {
    demoBadge: 'demo', demoMode: 'base de ejemplo en su navegador (SQLite), solo lectura', demoRo: 'La demo es de solo lectura: solo se aceptan lecturas (SELECT, WITH, EXPLAIN…).', quitDemo: 'Salir de la demo',
    back: '← volver', follow: 'abrir la fila referenciada', refsBtn: 'filas que apuntan a esta', refsTitle: 'Referenciada por', refsNone: 'ninguna fila apunta a esta', refsCost: 'DynamoDB: solo se consultan los índices secundarios (GSI), nunca un Scan', filtered: 'filtro',
    g2d: 'grafo 2D', g3d: '3D', gSphere: 'esfera', g3dHelp: 'una plataforma por tabla, su cápsula más alta cuantas más filas tiene la tabla, un flujo por clave foránea; haga clic en una tabla para abrirla', openTable: 'abrir la tabla →',
    unreachable: 'Puente inaccesible en {a}: ¿está en marcha? (¿y está permitido el acceso a la red local en el navegador?)',
    badToken: 'Token rechazado por el puente: reinícielo y abra el nuevo enlace.', ro: 'solo lectura', rw: 'escritura posible (--write)',
    store: 'conexiones:', keychain: 'contraseñas en el llavero del sistema',
    lock: '🔒 solo lectura', unlock: '🔓 escritura', lockHint: 'Solo lectura por defecto: desbloquee para modificar datos (cada escritura se confirma).',
    noWrite: 'el puente funciona sin --write', connRo: 'conexión en solo lectura',
    conns: 'Conexiones', add: '+ nueva', discover: '⌕ detectar', noConns: 'Ninguna conexión: añada una, o detecte las de ~/.pgpass, ~/.my.cnf, las variables de entorno y los perfiles AWS.',
    suggestions: 'Encontradas en su máquina (sin contraseña):', none: 'nada encontrado', missing: (p) => `falta el driver: pip3 install ${p}`,
    editConn: 'editar', open: 'abrir', close: 'cerrar', opened: 'abierta',
    db: 'base', schema: 'esquema', tree: 'Esquema', loading: 'cargando…', empty: '(vacío)', browse: 'recorrer', toEditor: 'al editor',
    run: '▶ ejecutar', explain: 'EXPLAIN', analyze: 'EXPLAIN ANALYZE', limit: 'máx. filas', history: 'historial', clear: 'borrar', running: 'ejecutando…',
    rows: (n) => `${n} fila(s)`, truncated: 'truncado (límite alcanzado)', affected: (n) => `${n} fila(s) modificada(s)`, rcu: (n) => `${n} RCU consumidas`, scanned: (n) => `${n} leídos`,
    estimate: (e) => `estimación: scan completo ≈ ${e.fullScanRcu} RCU (${e.items} elementos, ${e.bytes}, ${e.avg} B de media) · esta página ≈ ${e.pageRcu} RCU`,
    csv: '⇩ CSV', json: '⇩ JSON', pending: (n) => `${n} cambio(s) pendiente(s)`, apply: 'aplicar…', discard: 'descartar', addRow: '+ fila',
    confirmWrite: 'Confirmar la escritura', confirmDestr: 'Operación destructiva', typeName: (n) => `Escriba el nombre de la conexión (${n}) para confirmar:`, cancel: 'cancelar', ok: 'ejecutar',
    denied: 'rechazado por el puente', unlockFirst: 'Esta consulta modifica datos: desbloquee la escritura (🔒) primero.', applied: (n) => `${n} cambio(s) aplicado(s)`, failed: 'error',
    rel: '⇄ relaciones', query: '⌨ consulta', noFk: (n) => `${n} tabla(s), ninguna clave foránea.`, relHelp: 'Flecha: tabla que referencia → tabla referenciada. Arrastre una tabla para moverla, el fondo para desplazarse, rueda para zoom, clic para recorrer la tabla.',
    ph: {
      sql: 'SELECT * FROM … WHERE … LIMIT 100;   (Ctrl/⌘+Intro: ejecutar · Ctrl+Espacio: completar · una selección se ejecuta sola)',
      mongo: 'db.users.find({ age: { $gt: 30 } }, { name: 1 }).sort({ age: -1 }).limit(20)\ndb.orders.aggregate([{ $group: { _id: "$status", n: { $sum: 1 } } }])',
      redis: 'GET clave\nHGETALL user:1\nSCAN 0 MATCH session:* COUNT 100   (un comando por línea)',
      partiql: 'SELECT * FROM "Tabla" WHERE pk = \'valor\'   (PartiQL; o pase a Query / Scan)',
    },
    ddb: { mode: 'modo', query: 'Query', scan: 'Scan', partiql: 'PartiQL', table: 'tabla', index: 'índice', base: '(tabla)', pk: 'clave de partición', sk: 'clave de ordenación', any: '(todas)',
      filter: 'filtro', filterPh: '#s = :s AND #t > :t', names: 'nombres (#)', values: 'valores (:)', consistent: 'lectura coherente (×2 RCU)', desc: 'orden descendente', estimate: '≈ estimar', run: '▶ lanzar', next: 'página siguiente', gsiNoConsistent: 'sin lectura coherente en un GSI' },
    doc: { title: 'Modificar el documento', newTitle: 'Nuevo documento', save: 'guardar (por aplicar)', bad: 'JSON no válido:' },
    src: { session: 'escrita para esta sesión del puente', keychain: 'en el llavero', saved: 'guardada por el puente', pgpass: 'leída de ~/.pgpass', mycnf: 'leída de ~/.my.cnf', env: 'variable' },
    f: { name: 'nombre', engine: 'motor', host: 'host', port: 'puerto', user: 'usuario', password: 'contraseña', database: 'base', path: 'archivo SQLite', uri: 'URI (mongodb+srv://…)', sslmode: 'sslmode', tls: 'TLS', authSource: 'authSource', profile: 'perfil AWS', region: 'región', endpoint: 'endpoint (p. ej. http://localhost:8000 para DynamoDB Local)', tunnel: 'túnel' },
    tunnel: { none: 'ninguno', ssh: 'SSH (ssh -L)', ssm: 'AWS SSM', sshNote: 'su cliente ssh, con sus claves o su agente (sin contraseña)', ssmNote: 'aws ssm start-session hacia el host de la base, a través de una instancia', noSsh: 'falta ssh', noSsm: 'falta AWS CLI o session-manager-plugin' },
    remember: (k) => `recordarla (${k ? 'llavero del sistema' : 'archivo del puente, modo 600'})`, forget: 'olvidar la contraseña', pwKnown: (s) => `contraseña conocida: ${s} — deje vacío para conservarla`,
    save: 'guardar', test: 'probar', del: 'eliminar', delAsk: (n) => `¿Eliminar la conexión «${n}»?`, testOk: (v, ms) => `✓ ${v} (${ms} ms)`, savedOk: 'guardada', readOnlyConn: 'siempre en solo lectura (producción…)', envVar: 'o variable de entorno de la contraseña', color: 'color',
    keyType: (t, ttl, n) => `${t} · ${n} elemento(s) · ${ttl < 0 ? 'sin caducidad' : `caduca en ${ttl} s`}`,
    grid: { page: (a, b, n) => `${a}–${b} / ${n}`, prev: 'ant.', next: 'sig.', nul: 'NULL', grid: 'tabla', docs: 'documentos', edit: 'editar', del: 'eliminar', undel: 'conservar', empty: 'ninguna fila', sortHint: 'clic: ordenar', more: 'más' },
    copied: 'copiado', copy: 'copiar', plan: 'plan (JSON)',
  },
};
