import { createFormContinuity } from './form-continuity.mjs';
import { createShell } from './shell.mjs';
import { createWorkspace } from './workspace-view.mjs';
import { createDay } from './day-view.mjs';
import { createCareer, readCareerApplications } from './career-view.mjs';
import { createHome } from './home-view.mjs';
import { createAreas } from './areas-view.mjs';
import { readCalendar, calendarInfo } from './calendar.mjs';

// Consume the one-time activation capability before any network or asynchronous work.
const activation = location.hash.match(/^#activate=([A-Za-z0-9_-]{43})$/);
let activationCode = activation?.[1];
if (location.hash.startsWith('#activate='))
  history.replaceState(null, '', location.pathname + '#/home');
const content = document.querySelector('#content'),
  feedback = document.querySelector('#feedback');
let currentSession = null,
  ready = null,
  generation = 0,
  routeSerial = 0,
  openingExamples = false;
const allowedGrants = new Set([
  'personal:read',
  'personal:write',
  'finance-local:read',
  'finance-local:write',
  'attention-local:read',
  'attention-local:write',
  'career:read',
  'examples:open',
]);
const el = (tag, attributes = {}, ...children) => {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes))
    if (value !== null && value !== undefined && value !== false)
      node.setAttribute(name, String(value));
  node.append(
    ...children.filter((value) => value !== null && value !== undefined && value !== false),
  );
  return node;
};
const p = (text, cls = '') => el('p', { class: cls }, text),
  title = (text) => el('h1', { id: 'main-title', tabindex: '-1' }, text),
  link = (text, href, cls = '') => el('a', { href, class: cls }, text);
const button = (text, handler, cls = 'secondary') => {
  const b = el('button', { type: 'button', class: cls }, text);
  b.addEventListener('click', handler);
  return b;
};
const announce = (message, outcome = 'ok', scope = location.hash) => {
  feedback.textContent = message;
  feedback.dataset.outcome = outcome;
  feedback.dataset.scope = outcome === 'ok' ? scope : '';
};
const shell = createShell(),
  context = () => currentSession,
  epoch = () => generation;
let components = [];
function clearSession(message = null) {
  formContinuity.reset();
  generation++;
  routeSerial++;
  currentSession = null;
  delete document.documentElement.dataset.realm;
  components.forEach((component) => component.reset());
  shell.setSession(false);
  document.querySelector('#sign-out').hidden = true;
  document.querySelector('#context-banner').textContent = 'Espacio privado local';
  document.querySelector('#sidebar-context').textContent = 'Sin sesión';
  if (message) announce(message, 'error');
}
async function api(path, body, { signal } = {}) {
  const owner = currentSession,
    at = generation;
  if (!owner) throw Error('session_required');
  if (signal !== undefined && path !== '/api/workspace/read') throw Error('read_cancellation_only');
  const response = await fetch(path, {
    signal,
    method: body === undefined ? 'GET' : 'POST',
    credentials: 'same-origin',
    cache: 'no-store',
    redirect: 'error',
    headers: {
      'X-Grove-Context-ID': owner.contextID,
      ...(body === undefined
        ? {}
        : { 'Content-Type': 'application/json', 'X-Grove-CSRF': owner.csrf }),
    },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  // Context is checked before callers can inspect the business body, even on HTTP errors.
  if (
    response.headers.get('X-Grove-Context-ID') !== owner.contextID ||
    response.headers.get('X-Grove-Instance-ID') !== owner.instanceID
  ) {
    if (currentSession === owner) {
      clearSession('La respuesta no corresponde a este espacio. Abre de nuevo Grove OS.');
      renderSignedOut();
    }
    throw Error('context_mismatch');
  }
  if (at !== generation || owner !== currentSession) throw Error('session_changed');
  if (response.status === 401) {
    clearSession('La sesión terminó. Abre de nuevo Grove OS para continuar.');
    renderSignedOut();
    const error = Error('session_expired');
    error.status = 401;
    throw error;
  }
  return response;
}
const dependencies = { content, api, epoch, session: context, el, title, p, link, announce };
const workspace = createWorkspace(dependencies),
  day = createDay(dependencies),
  career = createCareer(dependencies),
  home = createHome(dependencies),
  areas = createAreas(dependencies);
components = [workspace, day, career, home, areas];
const formContinuity = createFormContinuity({
  content,
  session: context,
  restoreRoute: () => shell.restoreRoute(),
});

function validateReady(value, header) {
  if (
    !value ||
    typeof value !== 'object' ||
    value.schema !== 'grove-app-ready/v1' ||
    value.status !== 'ready' ||
    typeof header !== 'string' ||
    !header ||
    header !== value.contextID ||
    !['owner', 'examples'].includes(value.realm) ||
    !['contextID', 'datasetID', 'instanceID'].every(
      (key) =>
        typeof value[key] === 'string' && value[key].length >= 16 && value[key].length <= 100,
    )
  )
    throw Error('ready_context');
  return value;
}
function validateSession(value) {
  const keys = [
    'schema',
    'contextID',
    'datasetID',
    'realm',
    'instanceID',
    'grants',
    'csrf',
    'expiresAt',
  ];
  if (
    !value ||
    Object.keys(value).length !== keys.length ||
    !keys.every((key) => Object.hasOwn(value, key)) ||
    value.schema !== 'grove-app-session/v1' ||
    !ready ||
    !['contextID', 'datasetID', 'realm', 'instanceID'].every((key) => value[key] === ready[key]) ||
    !Array.isArray(value.grants) ||
    new Set(value.grants).size !== value.grants.length ||
    value.grants.some((grant) => !allowedGrants.has(grant)) ||
    typeof value.csrf !== 'string' ||
    value.csrf.length < 32 ||
    !Number.isFinite(Date.parse(value.expiresAt)) ||
    Date.parse(value.expiresAt) <= Date.now() ||
    (value.realm === 'examples' && value.grants.includes('examples:open'))
  )
    throw Error('session_contract');
  return value;
}
function setSession(value) {
  currentSession = validateSession(value);
  document.documentElement.dataset.realm = value.realm;
  generation++;
  components.forEach((component) => component.permissions(value.grants));
  shell.setSession(true, value.grants);
  document.querySelector('#area-navigation').hidden = false;
  document.querySelector('#sign-out').hidden = false;
  const examples = value.realm === 'examples';
  document.querySelector('#context-banner').textContent = '';
  document.querySelector('#sidebar-context').textContent = '';
  document.querySelector('#account-context').textContent = examples
    ? 'Los cambios de esta vista previa se guardan por separado.'
    : 'Tus registros se guardan en este equipo.';
  document.querySelector('#profile-context').textContent = examples ? 'Vista previa' : '';
  document
    .querySelector('#profile-button')
    .setAttribute(
      'aria-label',
      examples ? 'Abrir menú de Luis, vista previa' : 'Abrir menú de Luis',
    );
  document.title = examples ? 'Grove OS · Vista previa' : 'Grove OS';
}
function renderSignedOut() {
  const root = el(
    'section',
    { class: 'workspace app-session' },
    title('Tu espacio privado'),
    p('Abre Grove OS desde su acceso local para iniciar una sesión privada.', 'workspace-intro'),
    p('La ventana de ejemplos tiene su propio acceso y sus propios registros.'),
  );
  content.replaceChildren(root);
}
async function openExamples() {
  if (openingExamples || !currentSession?.grants.includes('examples:open')) return;
  openingExamples = true;
  try {
    const response = await api('/api/examples/open', {}),
      value = await response.json();
    if (!response.ok || value.status !== 'opened') throw Error('examples_open');
    announce('Se abrió otra ventana con ejemplos ficticios. Tu espacio sigue en esta ventana.');
  } catch {
    announce(
      'No se pudo abrir la ventana de ejemplos. Puedes usar el acceso local de Ejemplos.',
      'error',
    );
  } finally {
    openingExamples = false;
  }
}
async function information({ focusTitle = false } = {}) {
  const at = generation,
    request = routeSerial;
  const calendarRead = readCalendar(api).catch(() => null);
  const root = el(
    'div',
    { class: 'workspace app-information' },
    title('Estado de la información'),
    p(
      currentSession.realm === 'examples'
        ? 'Vista previa con datos de demostración.'
        : 'Estás en tu espacio personal privado.',
      'workspace-intro',
    ),
    el(
      'section',
      { class: 'app-section' },
      el('h2', {}, 'Tu organización'),
      p(
        'Pendientes, proyectos, objetivos, notas y Cartera se guardan en este equipo. Agenda y Atención muestran esos mismos registros.',
      ),
    ),
    el(
      'section',
      { class: 'app-section', 'data-exchange-source': '' },
      el('h2', {}, 'Tipo de cambio'),
      p(
        'Cartera estima en pesos lo que tienes en dólares o euros, con el precio de referencia del Banco de México (Banxico, el FIX) y del Banco Central Europeo (BCE). Tu banco cobra otro precio. Un programa aparte lo pide al abrir Grove OS; la app no se conecta a internet.',
      ),
    ),
    el(
      'section',
      { class: 'app-section', 'data-calendar-source': '' },
      el('h2', {}, 'Tu calendario'),
      p('Comprobando…', 'cal-info-state'),
      p(
        'Agenda e Inicio muestran los eventos de tu Google Calendar, solo para verlos. Para conectarlo, usa el acceso «Conectar calendario» y pega la «Dirección secreta en formato iCal». Un programa aparte los trae al abrir Grove OS; la app no se conecta a internet.',
      ),
    ),
    el(
      'section',
      { class: 'app-section' },
      el('h2', {}, 'Estudios y Studio'),
      p(
        'Puedes organizar tu trabajo propio aquí. La fuente académica y las fuentes compartidas del negocio siguen sin conectar.',
      ),
    ),
    el(
      'section',
      { class: 'app-section', 'data-career-source': '' },
      el('h2', {}, 'Candidaturas de Career'),
      p('Comprobando la fuente de sólo lectura…'),
    ),
  );
  if (currentSession.grants.includes('examples:open'))
    root.append(
      el(
        'section',
        { class: 'app-section' },
        el('h2', {}, 'Probar con ejemplos'),
        p(
          'Se abre una ventana independiente. Puedes volver a ésta para continuar con tus registros.',
        ),
        button('Abrir ejemplos ficticios', () => void openExamples()),
      ),
    );
  else
    root.append(
      el(
        'section',
        { class: 'app-section' },
        el('h2', {}, 'Volver a tu espacio'),
        p('Vuelve a la ventana de tu espacio personal o ábrela con su acceso local.'),
      ),
    );
  content.replaceChildren(root);
  if (focusTitle) root.querySelector('#main-title').focus();
  void calendarRead.then((value) => {
    if (generation === at && routeSerial === request)
      root.querySelector('[data-calendar-source] .cal-info-state').textContent =
        calendarInfo(value);
  });
  try {
    const value = await readCareerApplications(api);
    if (generation !== at || routeSerial !== request) return;
    root
      .querySelector('[data-career-source]')
      .replaceChildren(
        el('h2', {}, 'Candidaturas de Career'),
        p(
          value.status === 'available'
            ? currentSession.realm === 'examples'
              ? 'Datos de demostración · Sólo lectura.'
              : 'Fuente privada consultada · Sólo lectura.'
            : 'La fuente no pudo consultarse. No equivale a una lista vacía.',
        ),
        p(
          value.status === 'available'
            ? value.applications.length +
                ' candidaturas en el corte' +
                (value.truncated ? ' · Puede haber más registros.' : '.')
            : 'La cantidad de candidaturas no se pudo verificar.',
        ),
        link('Abrir candidaturas', '#/career/applications', 'workspace-text-link'),
      );
  } catch {
    if (generation === at && routeSerial === request)
      root.querySelector('[data-career-source]').append(p('No se pudo verificar la fuente.'));
  }
}
async function render({ focusTitle = true } = {}) {
  const request = ++routeSerial,
    requestedHash = location.hash;
  if (
    !(await formContinuity.beforeRoute(requestedHash)) ||
    request !== routeSerial ||
    requestedHash !== location.hash
  )
    return;
  components.forEach((component) => component.leave());
  if (!currentSession) {
    renderSignedOut();
    return;
  }
  if (Date.parse(currentSession.expiresAt) <= Date.now()) {
    clearSession('La sesión terminó. Abre de nuevo Grove OS.');
    renderSignedOut();
    return;
  }
  const path = location.hash.slice(1).split('?')[0] || '/home';
  if (feedback.dataset.scope && feedback.dataset.scope !== location.hash) {
    feedback.textContent = '';
    delete feedback.dataset.scope;
    delete feedback.dataset.outcome;
  }
  document.querySelectorAll('#area-navigation a').forEach((a) => {
    const own = a.getAttribute('href').slice(1),
      current =
        own === '/home'
          ? path === '/home'
          : own === '/tasks'
            ? /^\/(tasks|projects|objectives|plan|notes|review|drafts|search)(\/|$)/.test(path)
            : path === own || path.startsWith(own + '/');
    if (current) a.setAttribute('aria-current', 'page');
    else a.removeAttribute('aria-current');
  });
  try {
    if (path === '/home' || path === '/') await home.render({ focusTitle });
    else if (workspace.handles()) await workspace.render({ focusTitle });
    else if (day.handles()) await day.render({ focusTitle });
    else if (career.handles()) await career.render({ focusTitle });
    else if (areas.handles()) await areas.render({ focusTitle });
    else if (path === '/information') await information({ focusTitle });
    else {
      content.replaceChildren(
        title('Esta página no existe'),
        p('Puedes retomar desde Inicio.'),
        link('Volver al inicio', '#/home', 'secondary'),
      );
      if (focusTitle) content.querySelector('#main-title').focus();
    }
    if (request === routeSerial && currentSession) {
      const selected = workspace.handles()
        ? workspace
        : day.handles()
          ? day
          : career.handles()
            ? career
            : null;
      for (const component of [workspace, day, career])
        if (component !== selected) {
          const notice = component.pendingNotice?.();
          if (notice) content.prepend(notice);
        }
    }
  } catch {
    if (currentSession)
      content.replaceChildren(
        title('No se pudo abrir esta vista'),
        p('Tus registros no cambiaron. Vuelve a intentarlo.'),
        button('Reintentar', () => void render()),
      );
  }
}
addEventListener('hashchange', () => void render());
document.querySelector('#sign-out').addEventListener('click', async () => {
  if (!(await formContinuity.beforeSignOut())) return;
  try {
    await api('/api/session/revoke', {});
  } catch {
    announce(
      'La sesión local se cerró. No se pudo confirmar su revocación en el servicio.',
      'error',
    );
  } finally {
    clearSession();
    renderSignedOut();
    announce('Sesión cerrada en esta ventana.');
  }
});
document.addEventListener('visibilitychange', () => {
  if (!document.hidden && currentSession && Date.parse(currentSession.expiresAt) <= Date.now()) {
    clearSession('La sesión terminó. Abre de nuevo Grove OS.');
    renderSignedOut();
  }
});
async function start() {
  try {
    const response = await fetch('/api/ready', {
      credentials: 'omit',
      cache: 'no-store',
      redirect: 'error',
    });
    if (!response.ok) throw Error('not_ready');
    ready = validateReady(await response.json(), response.headers.get('X-Grove-Context-ID'));
    const code = activationCode;
    activationCode = undefined;
    const auth = await fetch('/api/session', {
      method: code ? 'POST' : 'GET',
      credentials: 'same-origin',
      cache: 'no-store',
      redirect: 'error',
      headers: {
        'X-Grove-Context-ID': ready.contextID,
        ...(code ? { 'Content-Type': 'application/json' } : {}),
      },
      ...(code ? { body: JSON.stringify({ code }) } : {}),
    });
    if (auth.headers.get('X-Grove-Context-ID') !== ready.contextID) throw Error('context_mismatch');
    if (!auth.ok) {
      renderSignedOut();
      return;
    }
    setSession(await auth.json());
    await render({ focusTitle: false });
  } catch {
    activationCode = undefined;
    clearSession();
    content.replaceChildren(
      title('El espacio no está disponible'),
      p('Abre Grove OS con su acceso local. Si ya estaba abierto, vuelve a iniciarlo desde ahí.'),
    );
  }
}
void start();
