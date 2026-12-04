import { createWorkQueue } from './work-queue.mjs';
// New unified entry. Filesystem stores and career credentials belong only to sibling actors.
import { createServer } from 'node:http';
import { createHash, randomBytes, timingSafeEqual } from 'node:crypto';
import { lstatSync, readFileSync, realpathSync, readdirSync, unlinkSync } from 'node:fs';
import { isAbsolute, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { strictJson } from './json-limits.mjs';
import { brokerClient } from './broker-client.mjs';
import { dailyLocalProjection, dispatchLocalPreference } from './day-projection.mjs';
const HOST = '127.0.0.1';
const hash = (x) => createHash('sha256').update(x).digest('hex');
const UUID = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/;
const keys = (o, n) =>
  o &&
  typeof o === 'object' &&
  !Array.isArray(o) &&
  Object.keys(o).length === n.length &&
  n.every((k) => Object.hasOwn(o, k));
class Denial extends Error {
  constructor(status, code) {
    super(code);
    this.status = status;
    this.code = code;
  }
}
function fileBytes(path, cap, mode) {
  const s = lstatSync(path);
  if (
    realpathSync(path) !== path ||
    !s.isFile() ||
    s.uid !== process.getuid() ||
    s.nlink !== 1 ||
    s.size > cap ||
    (mode !== undefined && (s.mode & 0o777) !== mode)
  )
    throw Error('input_refused');
  const b = readFileSync(path);
  const after = lstatSync(path);
  if (
    b.length !== s.size ||
    s.dev !== after.dev ||
    s.ino !== after.ino ||
    s.mtimeMs !== after.mtimeMs ||
    s.ctimeMs !== after.ctimeMs
  )
    throw Error('input_changed');
  return b;
}
function options(argv) {
  const expected = [
      '--port',
      '--context-file',
      '--activation-manifest',
      '--instance-id',
      '--broker-in',
      '--broker-out',
    ],
    o = {};
  for (let i = 0; i < argv.length; i += 2) {
    if (!expected.includes(argv[i]) || argv[i + 1] === undefined || Object.hasOwn(o, argv[i]))
      throw Error('arguments_refused');
    o[argv[i]] = argv[i + 1];
  }
  if (Object.keys(o).length !== expected.length || !UUID.test(o['--instance-id']))
    throw Error('arguments_refused');
  for (const k of ['--port', '--broker-in', '--broker-out'])
    if (!/^\d{1,5}$/.test(o[k])) throw Error('arguments_refused');
  o.port = Number(o['--port']);
  if (o.port < 1024 || o.port > 65535) throw Error('port_refused');
  for (const k of ['--context-file', '--activation-manifest'])
    if (!isAbsolute(o[k]) || realpathSync(o[k]) !== o[k]) throw Error('path_refused');
  return o;
}
function manifest(path, context, instanceID) {
  const v = strictJson(fileBytes(path, 4096, 0o600).toString('utf8'));
  const expires = Date.parse(v.expiresAt);
  if (
    !keys(v, [
      'schema',
      'contextID',
      'datasetID',
      'realm',
      'instanceID',
      'activationHash',
      'expiresAt',
    ]) ||
    v.schema !== 'grove-app-activation/v1' ||
    v.contextID !== context.contextID ||
    v.datasetID !== context.datasetID ||
    v.realm !== context.realm ||
    v.instanceID !== instanceID ||
    !/^[a-f0-9]{64}$/.test(v.activationHash) ||
    !Number.isFinite(expires) ||
    expires <= Date.now() ||
    expires > Date.now() + 10 * 60_000
  )
    throw Error('activation_refused');
  return v;
}
function requestOrigin(req, origin, publicLanding = false) {
  const sensitive = new Set([
    'host',
    'origin',
    'cookie',
    'x-grove-csrf',
    'content-type',
    'content-length',
    'x-grove-context-id',
  ]);
  const seen = new Set();
  for (let i = 0; i < req.rawHeaders.length; i += 2) {
    const k = req.rawHeaders[i].toLowerCase();
    if (sensitive.has(k) && seen.has(k)) throw new Denial(400, 'duplicate_header');
    seen.add(k);
  }
  if (req.headers.host !== origin.slice(7)) throw new Denial(403, 'host_denied');
  if (
    (req.headers['sec-fetch-site'] === 'cross-site' && !publicLanding) ||
    (req.headers.origin !== undefined && req.headers.origin !== origin) ||
    (req.method === 'POST' && req.headers.origin !== origin)
  )
    throw new Denial(403, 'origin_denied');
}
function bounded(value) {
  let count = 0;
  const todo = [[value, 0]];
  while (todo.length) {
    const [x, d] = todo.pop();
    if (++count > 4096 || d > 16) throw new Denial(400, 'request_complexity');
    if (x && typeof x === 'object') {
      for (const [k, v] of Object.entries(x)) {
        if (k.length > 100) throw new Denial(400, 'request_complexity');
        todo.push([v, d + 1]);
      }
    }
  }
}
async function jsonBody(req) {
  if (
    !/^application\/json(?:;\s*charset=utf-8)?$/i.test(req.headers['content-type'] ?? '') ||
    req.headers['transfer-encoding'] !== undefined
  )
    throw new Denial(415, 'json_body_required');
  const length = req.headers['content-length'];
  if (typeof length !== 'string' || !/^[1-9]\d{0,4}$/.test(length))
    throw new Denial(400, 'content_length_refused');
  if (Number(length) > 32768) throw new Denial(413, 'body_limit');
  let size = 0;
  const chunks = [];
  for await (const b of req) {
    size += b.length;
    if (size > 32768) throw new Denial(413, 'body_limit');
    chunks.push(b);
  }
  if (size !== Number(length)) throw new Denial(400, 'content_length_refused');
  let result;
  try {
    result = strictJson(
      new TextDecoder('utf-8', { fatal: true }).decode(Buffer.concat(chunks)),
      32768,
    );
  } catch {
    throw new Denial(400, 'invalid_json');
  }
  bounded(result);
  return result;
}
const folder = fileURLToPath(new URL('../web/', import.meta.url));
const assets = new Map([['/', ['index.html', 'text/html; charset=utf-8']]]);
assets.set('/day.css', ['day.css', 'text/css; charset=utf-8']);
assets.set('/fonts/fraunces.woff2', ['fonts/fraunces.woff2', 'font/woff2']);
assets.set('/fonts/geist-sans.woff2', ['fonts/geist-sans.woff2', 'font/woff2']);
assets.set('/fonts/schibstedgrotesk.woff2', ['fonts/schibstedgrotesk.woff2', 'font/woff2']);
assets.set('/fonts/splinesansmono.woff2', ['fonts/splinesansmono.woff2', 'font/woff2']);
assets.set('/fonts/onest.ttf', ['fonts/onest.ttf', 'font/ttf']);
assets.set('/fonts/zalandosans.ttf', ['fonts/zalandosans.ttf', 'font/ttf']);
assets.set('/icons/briefcase-business.svg', ['icons/briefcase-business.svg', 'image/svg+xml']);
assets.set('/icons/calendar-days.svg', ['icons/calendar-days.svg', 'image/svg+xml']);
assets.set('/icons/chevron-down.svg', ['icons/chevron-down.svg', 'image/svg+xml']);
assets.set('/icons/chevron-up.svg', ['icons/chevron-up.svg', 'image/svg+xml']);
assets.set('/icons/circle-user-round.svg', ['icons/circle-user-round.svg', 'image/svg+xml']);
assets.set('/icons/graduation-cap.svg', ['icons/graduation-cap.svg', 'image/svg+xml']);
assets.set('/icons/house.svg', ['icons/house.svg', 'image/svg+xml']);
assets.set('/icons/inbox.svg', ['icons/inbox.svg', 'image/svg+xml']);
assets.set('/icons/list-todo.svg', ['icons/list-todo.svg', 'image/svg+xml']);
assets.set('/icons/menu.svg', ['icons/menu.svg', 'image/svg+xml']);
assets.set('/icons/panels-top-left.svg', ['icons/panels-top-left.svg', 'image/svg+xml']);
assets.set('/icons/wallet-cards.svg', ['icons/wallet-cards.svg', 'image/svg+xml']);
assets.set('/navigation-context.mjs', ['navigation-context.mjs', 'text/javascript; charset=utf-8']);
assets.set('/app.mjs', ['app.mjs', 'text/javascript; charset=utf-8']);
assets.set('/areas-view.mjs', ['areas-view.mjs', 'text/javascript; charset=utf-8']);
assets.set('/career-view.mjs', ['career-view.mjs', 'text/javascript; charset=utf-8']);
assets.set('/day-domain.mjs', ['day-domain.mjs', 'text/javascript; charset=utf-8']);
assets.set('/day-view.mjs', ['day-view.mjs', 'text/javascript; charset=utf-8']);
assets.set('/finance-view.mjs', ['finance-view.mjs', 'text/javascript; charset=utf-8']);
assets.set('/home-view.mjs', ['home-view.mjs', 'text/javascript; charset=utf-8']);
assets.set('/shell.mjs', ['shell.mjs', 'text/javascript; charset=utf-8']);
assets.set('/workspace-domain.mjs', ['workspace-domain.mjs', 'text/javascript; charset=utf-8']);
assets.set('/workspace-home.mjs', ['workspace-home.mjs', 'text/javascript; charset=utf-8']);
assets.set('/workspace-view.mjs', ['workspace-view.mjs', 'text/javascript; charset=utf-8']);
assets.set('/app.css', ['app.css', 'text/css; charset=utf-8']);
assets.set('/navigation.css', ['navigation.css', 'text/css; charset=utf-8']);
assets.set('/records.css', ['records.css', 'text/css; charset=utf-8']);
assets.set('/actions.css', ['actions.css', 'text/css; charset=utf-8']);
assets.set('/leave-dialog.css', ['leave-dialog.css', 'text/css; charset=utf-8']);
assets.set('/form-continuity.mjs', ['form-continuity.mjs', 'text/javascript; charset=utf-8']);
assets.set('/charts.mjs', ['charts.mjs', 'text/javascript; charset=utf-8']);
assets.set('/insights.mjs', ['insights.mjs', 'text/javascript; charset=utf-8']);
assets.set('/insights.css', ['insights.css', 'text/css; charset=utf-8']);
assets.set('/polish.css', ['polish.css', 'text/css; charset=utf-8']);
assets.set('/tokens.css', ['tokens.css', 'text/css; charset=utf-8']);
assets.set('/theme.css', ['theme.css', 'text/css; charset=utf-8']);
assets.set('/week-charts.mjs', ['week-charts.mjs', 'text/javascript; charset=utf-8']);
assets.set('/section-charts.mjs', ['section-charts.mjs', 'text/javascript; charset=utf-8']);
assets.set('/exchange-rates.mjs', ['exchange-rates.mjs', 'text/javascript; charset=utf-8']);
assets.set('/exchange-rates.css', ['exchange-rates.css', 'text/css; charset=utf-8']);
assets.set('/calendar.mjs', ['calendar.mjs', 'text/javascript; charset=utf-8']);
assets.set('/calendar.css', ['calendar.css', 'text/css; charset=utf-8']);
assets.set('/ui-helpers.mjs', ['ui-helpers.mjs', 'text/javascript; charset=utf-8']);
assets.set('/navigation-halo.mjs', ['navigation-halo.mjs', 'text/javascript; charset=utf-8']);
assets.set('/styles.css', ['styles.css', 'text/css; charset=utf-8']);
assets.set('/workspace.css', ['workspace.css', 'text/css; charset=utf-8']);
async function main() {
  const config = options(process.argv.slice(2));
  const context = strictJson(fileBytes(config['--context-file'], 65536, 0o600).toString('utf8'));
  if (
    context.schema !== 'grove-app-context/v1' ||
    !UUID.test(context.contextID) ||
    !UUID.test(context.datasetID) ||
    !['owner', 'examples'].includes(context.realm) ||
    context.ownerUid !== process.getuid()
  )
    throw Error('context_refused');
  const instanceID = config['--instance-id'];
  const activation = manifest(config['--activation-manifest'], context, instanceID);
  const binding = {
    contextID: context.contextID,
    datasetID: context.datasetID,
    realm: context.realm,
    instanceID,
  };
  const broker = brokerClient(
    Number(config['--broker-in']),
    Number(config['--broker-out']),
    binding,
  );
  const cookieName = '__Host-grove_r12_' + instanceID.replaceAll('-', '');
  const sessions = new Map();
  let activationUsed = false,
    stopping = false;
  const grants = [
    'personal:read',
    'personal:write',
    'finance-local:read',
    'finance-local:write',
    'attention-local:read',
    'attention-local:write',
    'career:read',
    ...(context.realm === 'owner' ? ['examples:open'] : []),
  ];
  const appHost = 'ctx-' + context.contextID.replaceAll('-', '') + '.localhost';
  const origin = 'http://' + appHost + ':' + config.port;
  // Bound concurrent domain work separately from HTTP connections. Rapid hash
  // navigation may leave harmless reads in flight; a write waits for a slot and
  // revalidates its session at dispatch, while revoke bypasses this queue.
  const workQueue = createWorkQueue({
    capacity: 24,
    concurrency: 3,
    error: (status, code) => new Denial(status, code),
  });
  const scheduled = workQueue.run;
  function send(res, status, value = null, type = 'application/json; charset=utf-8', headers = {}) {
    const bytes =
      value === null
        ? Buffer.alloc(0)
        : Buffer.isBuffer(value)
          ? value
          : Buffer.from(JSON.stringify(value));
    if (bytes.length > 4 * 1024 * 1024) throw new Denial(503, 'response_limit');
    res.writeHead(status, {
      'Content-Type': type,
      'Content-Length': bytes.length,
      'Cache-Control': 'no-store',
      'X-Grove-Context-ID': context.contextID,
      'X-Grove-Instance-ID': instanceID,
      'X-Content-Type-Options': 'nosniff',
      'Referrer-Policy': 'no-referrer',
      'X-Frame-Options': 'DENY',
      'Cross-Origin-Resource-Policy': 'same-origin',
      'Cross-Origin-Opener-Policy': 'same-origin',
      'Content-Security-Policy':
        "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
      ...headers,
    });
    res.end(bytes);
  }
  const principal = (req) => {
    const matches = (req.headers.cookie ?? '')
      .split(';')
      .map((s) => s.trim().split('='))
      .filter(([k]) => k === cookieName);
    if (matches.length !== 1 || !/^[A-Za-z0-9_-]{43}$/.test(matches[0][1] ?? '')) return null;
    const key = hash(matches[0][1]),
      s = sessions.get(key);
    if (!s || s.expiresAt <= Date.now()) {
      sessions.delete(key);
      return null;
    }
    return { ...s, key };
  };
  const view = (s) => ({
    schema: 'grove-app-session/v1',
    ...binding,
    grants,
    csrf: s.csrf,
    expiresAt: new Date(s.expiresAt).toISOString(),
  });
  const cookie = (t) =>
    `${cookieName}=${t}; Secure; HttpOnly; SameSite=Strict; Path=/; Max-Age=${t ? 14400 : 0}`;
  const server = createServer(
    { requestTimeout: 50000, headersTimeout: 4000, keepAliveTimeout: 1000 },
    async (req, res) => {
      let phase = 'headers';
      try {
        const publicLanding =
          req.method === 'GET' &&
          req.url === '/' &&
          req.headers['sec-fetch-mode'] === 'navigate' &&
          req.headers['sec-fetch-dest'] === 'document';
        requestOrigin(req, origin, publicLanding);
        if (stopping) throw new Denial(503, 'server_stopping');
        const url = req.url;
        if (
          typeof url !== 'string' ||
          !url.startsWith('/') ||
          url.startsWith('//') ||
          /[\u0000-\u0020\u007f]/.test(url) ||
          url.includes('?')
        )
          throw new Denial(400, 'query_or_path_denied');
        if (req.method === 'GET' && assets.has(url)) {
          const [file, type] = assets.get(url);
          return send(res, 200, fileBytes(join(folder, file), 4 * 1024 * 1024), type);
        }
        if (req.method === 'GET' && url === '/api/ready')
          return send(res, 200, { schema: 'grove-app-ready/v1', ...binding, status: 'ready' });
        if (
          url.startsWith('/api/') &&
          url !== '/api/ready' &&
          req.headers['x-grove-context-id'] !== context.contextID
        )
          throw new Denial(403, 'context_denied');
        if (req.method === 'POST' && url === '/api/session') {
          const body = await jsonBody(req);
          if (
            !keys(body, ['code']) ||
            typeof body.code !== 'string' ||
            !/^[A-Za-z0-9_-]{43}$/.test(body.code) ||
            activationUsed ||
            Date.parse(activation.expiresAt) <= Date.now() ||
            !timingSafeEqual(Buffer.from(hash(body.code)), Buffer.from(activation.activationHash))
          )
            throw new Denial(403, 'activation_denied');
          const current = manifest(config['--activation-manifest'], context, instanceID);
          if (JSON.stringify(current) !== JSON.stringify(activation))
            throw new Denial(403, 'activation_denied');
          unlinkSync(config['--activation-manifest']);
          activationUsed = true;
          const token = randomBytes(32).toString('base64url'),
            s = {
              csrf: randomBytes(32).toString('base64url'),
              expiresAt: Date.now() + 4 * 60 * 60_000,
            };
          sessions.set(hash(token), s);
          return send(res, 200, view(s), undefined, { 'Set-Cookie': cookie(token) });
        }
        const who = principal(req);
        if (!who) throw new Denial(401, 'session_required');
        if (req.method === 'GET' && url === '/api/session') return send(res, 200, view(who));
        if (req.method === 'POST' && req.headers['x-grove-csrf'] !== who.csrf)
          throw new Denial(403, 'csrf_denied');
        if (req.method === 'POST' && url === '/api/session/revoke') {
          const body = await jsonBody(req);
          if (!keys(body, [])) throw new Denial(400, 'invalid_action');
          sessions.delete(who.key);
          // A fixed private-pipe event invalidates only this controller instance.
          // No HTTP route can request a new capability or choose an instance/root.
          let notified = false;
          try {
            const value = await broker.call('session.revoked', { instanceID });
            notified = value?.status === 200 && value.revoked === true;
          } catch {}
          const result = send(res, 204, null, undefined, { 'Set-Cookie': cookie('') });
          // If the control-plane receipt cannot be confirmed, this server cannot
          // remain reusable. Bound its own shutdown; never signal another process.
          if (!notified) {
            stopping = true;
            server.close();
            setTimeout(() => process.exit(2), 1000).unref();
          }
          return result;
        }
        phase = 'route';
        let operation,
          params = null;
        if (req.method === 'GET' && url === '/api/career/applications') operation = 'career.read';
        else if (req.method === 'GET' && url === '/api/information') operation = 'information.read';
        else if (req.method === 'GET' && url === '/api/exchange-rates') operation = 'rates.read';
        else if (req.method === 'GET' && url === '/api/calendar') operation = 'calendar.read';
        else if (req.method === 'POST') {
          const body = await jsonBody(req);
          if (url === '/api/workspace/read' || url === '/api/finance-local/read') {
            const choices = url.startsWith('/api/workspace')
              ? ['read', 'get', 'search']
              : ['read', 'get'];
            if (
              !keys(body, ['method', 'params']) ||
              !choices.includes(body.method) ||
              !body.params ||
              typeof body.params !== 'object' ||
              Array.isArray(body.params)
            )
              throw new Denial(400, 'invalid_read');
            operation =
              (url.startsWith('/api/workspace') ? 'workspace.' : 'finance.') + body.method;
            params = body.params;
          } else if (url === '/api/workspace/actions' || url === '/api/finance-local/actions') {
            operation = url.startsWith('/api/workspace') ? 'workspace.write' : 'finance.write';
            params = body;
          } else if (url === '/api/day/read') {
            operation = 'day.read';
            params = body;
          } else if (url === '/api/day/actions') {
            operation = 'day.write';
            params = body;
          } else if (url === '/api/examples/open') {
            if (context.realm !== 'owner') throw new Denial(403, 'scope_denied');
            if (!keys(body, [])) throw new Denial(400, 'invalid_action');
            operation = 'examples.open';
            params = body;
          }
        }
        if (!operation)
          throw new Denial(url.startsWith('/api/') ? 405 : 404, 'method_or_route_denied');
        const readOnly = /\.(?:read|get|search)$/.test(operation);
        const cancelled = readOnly ? () => req.aborted || res.destroyed : null;
        const revalidate = () => {
          if (cancelled?.()) throw new Denial(408, 'read_cancelled');
          if (principal(req)?.key !== who.key) throw new Denial(401, 'session_required');
        };
        const store = {
          workspaceRead: (_p, m, v) => broker.call('workspace.' + m, v),
          financeRead: (_p, m, v) => broker.call('finance.' + m, v),
          attentionLocal: (_p, m, v) => broker.call('attention.' + m, v),
        };
        const actor = { grants };
        phase = 'dispatch';
        const result = await scheduled(async () => {
          revalidate();
          return operation === 'day.read'
            ? dailyLocalProjection(actor, store, params, { revalidate })
            : operation === 'day.write'
              ? dispatchLocalPreference(actor, store, params, { revalidate })
              : broker.call(operation, params);
        }, cancelled);
        if (res.destroyed) return;
        if (principal(req)?.key !== who.key) throw new Denial(401, 'session_required');
        const status = Number.isInteger(result.status) ? result.status : 200;
        if (![200, 201, 400, 401, 403, 404, 409, 413, 422, 429, 503].includes(status))
          throw new Denial(503, 'source_unavailable');
        return send(res, status, result);
      } catch (error) {
        if (res.destroyed) return;
        if (!(error instanceof Denial))
          process.stderr.write(
            JSON.stringify({
              event: 'app_request_failed',
              phase,
              errorClass: error?.constructor?.name ?? 'Error',
              code: /^[a-z_]{1,100}$/.test(error?.message ?? '')
                ? error.message
                : 'operation_failed',
            }) + '\n',
          );
        if (!res.headersSent)
          send(res, Number.isInteger(error.status) ? error.status : 503, {
            error:
              typeof (error.code ?? error.reason) === 'string'
                ? (error.code ?? error.reason)
                : 'source_unavailable',
          });
        else res.destroy();
      }
    },
  );
  server.maxConnections = 32;
  server.on('clientError', (_e, s) =>
    s.end('HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n'),
  );
  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(config.port, HOST, resolve);
  });
  process.stdout.write(
    JSON.stringify({
      schema: 'grove-app-ready/v1',
      ...binding,
      status: 'ready',
      host: HOST,
      port: config.port,
      origin,
      pid: process.pid,
    }) + '\n',
  );
  const stop = () => {
    if (stopping) return;
    stopping = true;
    sessions.clear();
    server.close(() => {
      broker.close();
      process.exit(0);
    });
    setTimeout(() => {
      broker.close();
      process.exit(1);
    }, 6000).unref();
  };
  process.once('SIGTERM', stop);
  process.once('SIGINT', stop);
}
main().catch(() => {
  process.stderr.write('app_server_start_refused\n');
  process.exitCode = 1;
});
