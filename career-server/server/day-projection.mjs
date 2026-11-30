// Pure projection. Principal and store binding are supplied by the trusted caller.
export class Rejection extends Error {
  constructor(status, reason) {
    super(reason);
    this.status = status;
    this.reason = reason;
    this.code = reason;
  }
}
const keysAre = (value, names) =>
  value !== null &&
  typeof value === 'object' &&
  !Array.isArray(value) &&
  Object.keys(value).length === names.length &&
  names.every((name) => Object.hasOwn(value, name));
const authorize = (principal, grant) => {
  if (!principal) throw new Rejection(401, 'session_required');
  if (!Array.isArray(principal.grants) || !principal.grants.includes(grant))
    throw new Rejection(403, 'scope_denied');
  return principal;
};
const accessFailure = (error) =>
  error instanceof Rejection ||
  [401, 403].includes(error?.status) ||
  (error?.status === 408 && error?.code === 'read_cancelled');
const workspaceSchema = 'grove-local-personal-workspace/v3',
  financeSchema = 'grove-local-finance/v1';
const schema = 'grove-local-day/v1';
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
export function civil(value) {
  return (
    typeof value === 'string' &&
    /^(?:19|20|21|22)\d{2}-\d{2}-\d{2}$/.test(value) &&
    value <= '2200-12-31' &&
    Number.isFinite(Date.parse(value + 'T12:00:00Z')) &&
    new Date(value + 'T12:00:00Z').toISOString().slice(0, 10) === value
  );
}
export function localToday(now = Date.now()) {
  return new Intl.DateTimeFormat('en-CA', {
    timeZone: 'America/Mazatlan',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(new Date(now));
}
const ver = (v) => Number.isSafeInteger(v) && v >= 1 && v <= 1000000;
const text = (v) => typeof v === 'string' && v.trim().length > 0 && v.length <= 200;
const nullableDate = (v) => v === null || civil(v);
function taskRecord(r) {
  return (
    r?.entity === 'task' &&
    r.source === 'local-personal' &&
    uuid.test(r.id) &&
    ver(r.version) &&
    text(r.title) &&
    ['personal', 'studies', 'studio', 'career'].includes(r.area) &&
    ['low', 'normal', 'high'].includes(r.priority) &&
    ['pending', 'in_progress', 'completed'].includes(r.status) &&
    typeof r.archived === 'boolean' &&
    nullableDate(r.plannedDate) &&
    nullableDate(r.dueDate)
  );
}
function obligationRecord(r) {
  return (
    r?.entity === 'obligation' &&
    r.source === 'local-finance' &&
    uuid.test(r.id) &&
    ver(r.version) &&
    text(r.title) &&
    ['MXN', 'USD', 'EUR'].includes(r.currency) &&
    ['payable', 'receivable'].includes(r.direction) &&
    typeof r.archived === 'boolean' &&
    typeof r.cancelled === 'boolean' &&
    Number.isSafeInteger(r.amountMinor) &&
    r.amountMinor > 0 &&
    r.amountMinor <= 1000000000000 &&
    Number.isSafeInteger(r.paidMinor) &&
    r.paidMinor >= 0 &&
    Number.isSafeInteger(r.remainingMinor) &&
    r.remainingMinor >= 0 &&
    r.paidMinor + r.remainingMinor === r.amountMinor &&
    nullableDate(r.dueDate) &&
    r.status ===
      (r.cancelled
        ? 'cancelled'
        : r.paidMinor === 0
          ? 'open'
          : r.remainingMinor === 0
            ? 'recorded_paid'
            : 'partial')
  );
}
function prefRecord(pref, ref) {
  return (
    pref &&
    uuid.test(pref.id) &&
    pref.kind === 'actionable' &&
    pref.source === 'local-attention' &&
    pref.sourceType === ref.sourceType &&
    pref.sourceId === ref.sourceId &&
    ver(pref.sourceVersion) &&
    ver(pref.version) &&
    nullableDate(pref.snoozedUntil)
  );
}
const dayMs = 86400000,
  previous = (day) => new Date(Date.parse(day + 'T12:00:00Z') - dayMs).toISOString().slice(0, 10);
const has = (p, g) => p?.grants?.includes(g) === true;
function reject(status, reason) {
  throw new Rejection(status, reason);
}
function page(value, source, view) {
  if (
    !value ||
    value.schema !== (source === 'local-personal' ? workspaceSchema : financeSchema) ||
    value.source !== source ||
    value.view !== view ||
    !Array.isArray(value.items) ||
    value.items.length > 100 ||
    !Number.isInteger(value.limit) ||
    value.limit < 1 ||
    value.limit > 100 ||
    value.items.length > value.limit ||
    !Number.isSafeInteger(value.total) ||
    value.total < value.items.length ||
    !(value.nextCursor === null || typeof value.nextCursor === 'string') ||
    !Number.isSafeInteger(value.revision) ||
    value.revision < 0 ||
    (value.status ?? 200) >= 400 ||
    new Set(value.items.map((r) => r?.id)).size !== value.items.length
  )
    throw Error('local_page_unavailable');
  return value;
}
function workspaceDashboard(value) {
  const revision = value?.todayTasks?.revision;
  if (
    value?.schema !== workspaceSchema ||
    value.source !== 'local-personal' ||
    !Number.isSafeInteger(revision) ||
    revision < 0 ||
    (Object.hasOwn(value, 'revision') && value.revision !== revision) ||
    !value.totals ||
    typeof value.totals !== 'object' ||
    !Number.isSafeInteger(value.totals.targets) ||
    value.totals.targets < 0
  )
    throw Error('local_dashboard_unavailable');
  for (const [key, view] of [
    ['todayTasks', 'tasks'],
    ['overdueTasks', 'tasks'],
    ['upcomingTasks', 'tasks'],
    ['unplannedTasks', 'tasks'],
    ['activeProjects', 'projects'],
    ['activeGoals', 'goals'],
    ['recentNotes', 'notes'],
    ['weekReview', 'reviews'],
  ]) {
    page(value[key], 'local-personal', view);
    if (value[key].revision !== revision) throw Error('local_revision_changed');
  }
  return value;
}
function financeDashboardValid(value) {
  if (
    value?.schema !== financeSchema ||
    value.source !== 'local-finance' ||
    !Number.isSafeInteger(value.revision) ||
    value.revision < 0 ||
    !Array.isArray(value.totals)
  )
    throw Error('local_dashboard_unavailable');
  for (const key of ['upcoming', 'overdue', 'undated']) {
    page(value[key], 'local-finance', 'obligations');
    if (value[key].revision !== value.revision) throw Error('local_revision_changed');
  }
  return value;
}
function consistent(values) {
  if (new Set(values.map((v) => v.revision)).size !== 1) throw Error('local_revision_changed');
}
export function dayRequest(body) {
  if (
    !body ||
    !keysAre(body, ['view', 'today', 'from', 'to']) ||
    !['home', 'attention', 'agenda'].includes(body.view) ||
    ![body.today, body.from, body.to].every(civil) ||
    body.from > body.to ||
    (Date.parse(body.to) - Date.parse(body.from)) / dayMs > 61
  )
    reject(400, 'invalid_day_window');
  return body;
}
export function requireDayRead(principal) {
  authorize(principal, 'attention-local:read');
  if (!has(principal, 'personal:read') && !has(principal, 'finance-local:read'))
    reject(403, 'scope_denied');
}
export async function dailyLocalProjection(
  principal,
  store,
  body,
  { revalidate = () => {}, now = Date.now } = {},
) {
  requireDayRead(principal);
  const q = dayRequest(body),
    sources = {
      personal: { status: has(principal, 'personal:read') ? 'unavailable' : 'not_permitted' },
      finance: { status: has(principal, 'finance-local:read') ? 'unavailable' : 'not_permitted' },
      career: { status: 'not_connected' },
      studies: { status: 'not_connected' },
    };
  const checked = async (fn) => {
    revalidate();
    const value = await fn();
    revalidate();
    if ([401, 403].includes(value?.status)) reject(value.status, 'scope_denied');
    return value;
  };
  const items = new Map(),
    coverage = { crossStoreAtomic: false, personal: null, finance: null };
  let personalDashboard = null,
    financeDashboard = null,
    truncated = false;
  if (has(principal, 'personal:read')) {
    try {
      const params = [
        { archived: false, status: 'open', plannedFrom: q.from, plannedTo: q.to },
        { archived: false, status: 'open', dueFrom: q.from, dueTo: q.to },
      ];
      if (q.view !== 'agenda' && q.today > '1900-01-01')
        params.push({ archived: false, status: 'open', dueTo: previous(q.today) });
      if (q.view !== 'agenda') params.push({ archived: false, status: 'open', plannedDate: null });
      const pages = [];
      for (const filters of params)
        pages.push(
          page(
            await checked(() =>
              store.workspaceRead(principal, 'read', { view: 'tasks', limit: 100, filters }),
            ),
            'local-personal',
            'tasks',
          ),
        );
      if (q.view === 'home')
        personalDashboard = workspaceDashboard(
          await checked(() =>
            store.workspaceRead(principal, 'read', { view: 'dashboard', today: q.today }),
          ),
        );
      consistent([
        ...pages,
        ...(personalDashboard
          ? [
              'todayTasks',
              'overdueTasks',
              'upcomingTasks',
              'unplannedTasks',
              'activeProjects',
              'activeGoals',
              'recentNotes',
              'weekReview',
            ].map((k) => personalDashboard[k])
          : []),
      ]);
      const seen = new Map();
      for (const p of pages)
        for (const r of p.items) {
          if (!taskRecord(r) || r.archived || !['pending', 'in_progress'].includes(r.status))
            throw Error('invalid_task_projection');
          if (
            seen.has(r.id) &&
            [
              'version',
              'title',
              'area',
              'priority',
              'plannedDate',
              'dueDate',
              'status',
              'archived',
            ].some((key) => seen.get(r.id)[key] !== r[key])
          )
            throw Error('local_revision_changed');
          seen.set(r.id, r);
        }
      for (const r of seen.values())
        items.set('task:' + r.id, {
          id: 'task:' + r.id,
          sourceType: 'task',
          sourceId: r.id,
          sourceVersion: r.version,
          title: r.title,
          href: '#/tasks/' + r.id,
          area: r.area,
          priority: r.priority,
          plannedDate: r.plannedDate,
          dueDate: r.dueDate,
          status: r.status,
        });
      const partial = pages.some((p) => p.total > p.items.length);
      truncated ||= partial;
      sources.personal = { status: 'available', revision: pages[0].revision, truncated: partial };
      coverage.personal = {
        queries: pages.map((p) => ({ returned: p.items.length, total: p.total })),
        uniqueReturned: seen.size,
        complete: !partial,
      };
    } catch (error) {
      if (accessFailure(error)) throw error;
      personalDashboard = null;
      for (const [id, item] of items) if (item.sourceType === 'task') items.delete(id);
      sources.personal = { status: 'unavailable' };
      coverage.personal = { complete: false };
      truncated = true;
    }
  }
  if (has(principal, 'finance-local:read')) {
    try {
      const filters = {
        archived: false,
        outstanding: true,
        dueTo: q.to,
        ...(q.view === 'agenda' ? { dueFrom: q.from } : {}),
      };
      const p = page(
        await checked(() =>
          store.financeRead(principal, 'read', { view: 'obligations', limit: 100, filters }),
        ),
        'local-finance',
        'obligations',
      );
      if (q.view === 'home')
        financeDashboard = financeDashboardValid(
          await checked(() =>
            store.financeRead(principal, 'read', { view: 'dashboard', today: q.today }),
          ),
        );
      consistent([p, ...(financeDashboard ? [financeDashboard] : [])]);
      for (const r of p.items) {
        if (
          !obligationRecord(r) ||
          r.archived ||
          r.cancelled ||
          r.remainingMinor <= 0 ||
          !civil(r.dueDate)
        )
          throw Error('invalid_finance_projection');
        items.set('obligation:' + r.id, {
          id: 'obligation:' + r.id,
          sourceType: 'obligation',
          sourceId: r.id,
          sourceVersion: r.version,
          title: r.title,
          href: '#/cartera/' + r.id,
          area: 'cartera',
          priority: 'normal',
          plannedDate: null,
          dueDate: r.dueDate,
          status: r.status,
          amountMinor: r.amountMinor,
          remainingMinor: r.remainingMinor,
          currency: r.currency,
          direction: r.direction,
        });
      }
      const partial = p.total > p.items.length;
      truncated ||= partial;
      sources.finance = { status: 'available', revision: p.revision, truncated: partial };
      coverage.finance = { returned: p.items.length, total: p.total, complete: !partial };
    } catch (error) {
      if (accessFailure(error)) throw error;
      financeDashboard = null;
      for (const [id, item] of items) if (item.sourceType === 'obligation') items.delete(id);
      sources.finance = { status: 'unavailable' };
      coverage.finance = { complete: false };
      truncated = true;
    }
  }
  const rank = (r) =>
    r.dueDate && r.dueDate < q.today
      ? 0
      : r.plannedDate === q.today || r.dueDate === q.today
        ? 1
        : 2;
  const available = [...items.values()].sort(
    (a, b) =>
      rank(a) - rank(b) ||
      (a.priority === 'high' ? 0 : 1) - (b.priority === 'high' ? 0 : 1) ||
      (a.dueDate ?? a.plannedDate ?? '9999').localeCompare(b.dueDate ?? b.plannedDate ?? '9999') ||
      a.id.localeCompare(b.id),
  );
  const all = available.slice(0, 400);
  if (available.length > all.length) truncated = true;
  coverage.output = {
    returned: all.length,
    availableBeforeLimit: available.length,
    limit: 400,
    complete: available.length <= 400,
  };
  const preferences = [];
  for (let i = 0; i < Math.max(1, all.length); i += 200) {
    const refs = all
      .slice(i, i + 200)
      .map(({ sourceType, sourceId, sourceVersion }) => ({ sourceType, sourceId, sourceVersion }));
    let response;
    try {
      response = await checked(() => store.attentionLocal(principal, 'read', { refs }));
    } catch (error) {
      if (accessFailure(error)) throw error;
      reject(503, 'day_preferences_unavailable');
    }
    if (
      response?.schema !== 'grove-local-attention-preferences/v1' ||
      response.source !== 'local-attention' ||
      (response.status ?? 200) !== 200 ||
      !Number.isSafeInteger(response.revision) ||
      response.revision < 0 ||
      !Array.isArray(response.entries) ||
      response.entries.length !== refs.length
    )
      reject(503, 'day_preferences_unavailable');
    const expected = new Map(refs.map((r) => [r.sourceType + ':' + r.sourceId, r]));
    for (const entry of response.entries) {
      const key = entry.sourceType + ':' + entry.sourceId,
        ref = expected.get(key);
      if (!ref || entry.sourceVersion !== ref.sourceVersion)
        reject(503, 'day_preferences_unavailable');
      expected.delete(key);
    }
    if (expected.size) reject(503, 'day_preferences_unavailable');
    preferences.push(response);
  }
  if (new Set(preferences.map((p) => p.revision)).size > 1) reject(409, 'day_preferences_changed');
  const map = new Map();
  for (const p of preferences)
    for (const e of p.entries) {
      map.set(e.sourceType + ':' + e.sourceId, e.preference);
    }
  const result = all.map((r) => {
    const pref = map.get(r.id) ?? null;
    if (pref && !prefRecord(pref, r)) reject(503, 'day_preferences_unavailable');
    return {
      ...r,
      preference: pref,
      preferenceStale: pref !== null && pref.sourceVersion !== r.sourceVersion,
      snoozed:
        pref !== null &&
        pref.sourceVersion === r.sourceVersion &&
        pref.snoozedUntil !== null &&
        pref.snoozedUntil > q.today,
    };
  });
  result.sort(
    (a, b) =>
      rank(a) - rank(b) ||
      (a.priority === 'high' ? 0 : 1) - (b.priority === 'high' ? 0 : 1) ||
      (a.dueDate ?? a.plannedDate ?? '9999').localeCompare(b.dueDate ?? b.plannedDate ?? '9999') ||
      a.id.localeCompare(b.id),
  );
  return {
    schema,
    view: q.view,
    today: q.today,
    from: q.from,
    to: q.to,
    observedAt: new Date(now()).toISOString(),
    sources,
    items: result,
    truncated,
    coverage,
    personalDashboard,
    financeDashboard,
  };
}
export function preferenceAction(body) {
  const names = [
    'type',
    'sourceType',
    'sourceId',
    'expectedSourceVersion',
    'expectedVersion',
    'until',
    'idempotency_key',
  ];
  if (
    !keysAre(body, names) ||
    !['snooze_item', 'clear_snooze'].includes(body.type) ||
    !['task', 'obligation'].includes(body.sourceType) ||
    typeof body.sourceId !== 'string' ||
    !uuid.test(body.sourceId) ||
    typeof body.idempotency_key !== 'string' ||
    !uuid.test(body.idempotency_key) ||
    !ver(body.expectedSourceVersion) ||
    !Number.isSafeInteger(body.expectedVersion) ||
    body.expectedVersion < 0 ||
    body.expectedVersion > 1000000 ||
    (body.type === 'snooze_item' ? !civil(body.until) : body.until !== null)
  )
    reject(400, 'invalid_attention_action');
  return body;
}
function checkedPreferenceResult(value, action, onlyReplay) {
  const duplicate = value?.outcome === 'duplicate';
  const { preference, receipt } = value ?? {};
  const status = duplicate || action.expectedVersion > 0 ? 200 : 201;
  if (
    !value ||
    value.status !== status ||
    (onlyReplay && !duplicate) ||
    (!duplicate && value.outcome !== 'ok') ||
    !prefRecord(preference, action) ||
    preference.version !== action.expectedVersion + 1 ||
    preference.sourceVersion !== action.expectedSourceVersion ||
    preference.snoozedUntil !== action.until ||
    receipt?.id !== action.idempotency_key ||
    receipt.preferenceId !== preference.id ||
    receipt.version !== preference.version ||
    receipt.kind !== preference.kind ||
    receipt.sourceId !== action.sourceId ||
    receipt.sourceType !== action.sourceType ||
    receipt.operation !== action.type ||
    receipt.sourceVersion !== action.expectedSourceVersion
  )
    reject(503, 'day_preferences_unavailable');
  return value;
}
export async function dispatchLocalPreference(
  principal,
  store,
  body,
  { revalidate = () => {}, today = localToday() } = {},
) {
  authorize(principal, 'attention-local:write');
  const action = preferenceAction(body);
  if (!civil(today)) reject(400, 'invalid_today');
  authorize(principal, action.sourceType === 'task' ? 'personal:read' : 'finance-local:read');
  // The broker checks the source and writes under its lock. An expired
  // snooze can replay an existing receipt but cannot start a new write.
  const expired = action.type === 'snooze_item' && action.until <= today;
  revalidate();
  const result = await store.attentionLocal(principal, expired ? 'replay' : 'write', action);
  revalidate();
  if (expired && result?.status === 404)
    return { status: 400, error: 'snooze_requires_future_date' };
  if (
    result?.status === 409 ||
    (!expired && [400, 401, 403, 404, 413, 422, 429, 503].includes(result?.status))
  )
    return result;
  return checkedPreferenceResult(result, action, expired);
}
