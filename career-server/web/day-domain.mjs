import { UUID, civilDate, today, weekStart, plusDays, dateLabel } from './workspace-domain.mjs';
export { UUID, civilDate, today, weekStart, plusDays, dateLabel };
export const DAY_SCHEMA = 'grove-local-day/v1';
export const FINANCE_SCHEMA = 'grove-local-finance/v1';
export const currencies = Object.freeze({ MXN: 'MXN', USD: 'USD', EUR: 'EUR' });
export const directions = Object.freeze({ payable: 'Por pagar', receivable: 'Por recibir' });
export const financeStatuses = Object.freeze({
  open: 'Pendiente',
  partial: 'Registro parcial',
  recorded_paid: 'Importe registrado',
  cancelled: 'Cancelada',
  recorded: 'Registrado',
  reversed: 'Revertido',
});
export const sourceLabels = Object.freeze({
  personal: 'Pendientes propios',
  finance: 'Cartera personal',
});
export const sourceTypeLabels = Object.freeze({
  task: 'Pendiente',
  obligation: 'Registro de Cartera',
});
const object = (v) => v !== null && typeof v === 'object' && !Array.isArray(v);
const text = (v, n) => typeof v === 'string' && v.length <= n;
const integer = (v, lo = 0, hi = Number.MAX_SAFE_INTEGER) =>
  Number.isSafeInteger(v) && v >= lo && v <= hi;
const nullableDate = (v) => v === null || civilDate(v);
export function moneyInput(value) {
  if (typeof value !== 'string') throw Error('finance_amount');
  const s = value.trim().replace(',', '.');
  if (!/^(?:0|[1-9]\d{0,10})(?:\.\d{1,2})?$/.test(s)) throw Error('finance_amount');
  const [whole, fraction = ''] = s.split('.');
  const minor = BigInt(whole) * 100n + BigInt(fraction.padEnd(2, '0'));
  if (minor < 1n || minor > 1000000000000n) throw Error('finance_amount');
  return Number(minor);
}
export function amountInput(minor) {
  if (!integer(minor, 0, 1000000000000)) throw Error('finance_amount');
  const v = BigInt(minor);
  return String(v / 100n) + '.' + String(v % 100n).padStart(2, '0');
}
export function money(minor, currency) {
  if (!integer(minor) || !Object.hasOwn(currencies, currency)) return 'Importe no disponible';
  const n = BigInt(minor);
  return (
    new Intl.NumberFormat('es-MX', { maximumFractionDigits: 0 }).format(n / 100n) +
    '.' +
    String(n % 100n).padStart(2, '0') +
    ' ' +
    currency
  );
}
export function financeHref(entity, id) {
  if (!UUID.test(id) || !['obligation', 'payment'].includes(entity))
    throw Error('finance_identity');
  return entity === 'payment' ? '#/cartera/payments/' + id : '#/cartera/' + id;
}
export function financeRoute(hash) {
  const [path, raw = ''] = hash.replace(/^#/, '').split('?', 2),
    parts = path.split('/').filter(Boolean),
    p = new URLSearchParams(raw);
  if (parts[0] !== 'cartera' || parts[1] === 'examples' || path !== '/' + parts.join('/'))
    return { valid: false, path };
  const payment = parts[1] === 'payments',
    id = UUID.test(parts[payment ? 2 : 1] ?? '') ? parts[payment ? 2 : 1] : null;
  let mode = 'list',
    valid = false;
  if (parts.length === 1) {
    valid = true;
    mode = 'list';
  } else if (!payment && parts[1] === 'new' && parts.length === 2) {
    valid = true;
    mode = 'new';
  } else if (payment && id && parts.length === 3) {
    valid = true;
    mode = 'payment';
  } else if (payment && id && parts[3] === 'reverse' && parts.length === 4) {
    valid = true;
    mode = 'reverse';
  } else if (!payment && id && parts.length === 2) {
    valid = true;
    mode = 'detail';
  } else if (!payment && id && parts[2] === 'edit' && parts.length === 3) {
    valid = true;
    mode = 'edit';
  } else if (
    !payment &&
    id &&
    parts[2] === 'payments' &&
    parts[3] === 'new' &&
    parts.length === 4
  ) {
    valid = true;
    mode = 'record-payment';
  }
  const filter = ['pending', 'all', 'archived', 'cancelled', 'recorded_paid'].includes(
    p.get('filter'),
  )
    ? p.get('filter')
    : 'pending';
  return {
    valid,
    path,
    id,
    mode,
    filter,
    q: (p.get('q') ?? '').slice(0, 100),
    direction: Object.hasOwn(directions, p.get('direction')) ? p.get('direction') : '',
    currency: Object.hasOwn(currencies, p.get('currency')) ? p.get('currency') : '',
    cursor: (p.get('cursor') ?? '').slice(0, 2000),
  };
}
export function financeQuery(r, change = {}) {
  const x = { ...r, ...change };
  return new URLSearchParams(
    Object.entries({
      filter: x.filter === 'pending' ? '' : x.filter,
      q: x.q,
      direction: x.direction,
      currency: x.currency,
      cursor: x.cursor,
    }).filter(([, v]) => v !== '' && v !== null && v !== undefined),
  ).toString();
}
export function financeListHref(r, change = {}) {
  const q = financeQuery(r, change);
  return '#/cartera' + (q ? '?' + q : '');
}
export function financeFilters(r) {
  const f = { archived: r.filter === 'archived' };
  if (r.q) f.q = r.q;
  if (r.direction) f.direction = r.direction;
  if (r.currency) f.currency = r.currency;
  if (r.filter === 'pending') f.outstanding = true;
  else if (['cancelled', 'recorded_paid'].includes(r.filter)) f.status = r.filter;
  return f;
}
export function validateFinanceRecord(v, entity) {
  if (
    !object(v) ||
    v.source !== 'local-finance' ||
    !['obligation', 'payment'].includes(v.entity) ||
    (entity && v.entity !== entity) ||
    !UUID.test(v.id) ||
    !integer(v.version, 1) ||
    !text(v.createdAt, 40) ||
    !text(v.updatedAt, 40)
  )
    throw Error('finance_contract');
  if (v.entity === 'obligation') {
    if (
      !text(v.title, 200) ||
      !v.title ||
      !Object.hasOwn(directions, v.direction) ||
      !Object.hasOwn(currencies, v.currency) ||
      !integer(v.amountMinor, 1, 1000000000000) ||
      !integer(v.paidMinor, 0, v.amountMinor) ||
      !integer(v.remainingMinor, 0, v.amountMinor) ||
      v.paidMinor + v.remainingMinor !== v.amountMinor ||
      !nullableDate(v.dueDate) ||
      !text(v.note, 2000) ||
      typeof v.cancelled !== 'boolean' ||
      typeof v.archived !== 'boolean' ||
      !['open', 'partial', 'recorded_paid', 'cancelled'].includes(v.status)
    )
      throw Error('finance_contract');
  } else if (
    !UUID.test(v.obligationId) ||
    !integer(v.amountMinor, 1, 1000000000000) ||
    !Object.hasOwn(currencies, v.currency) ||
    !civilDate(v.paidOn) ||
    !text(v.note, 2000) ||
    !['recorded', 'reversed'].includes(v.status) ||
    !(v.reversalReason === null || text(v.reversalReason, 500)) ||
    !(v.reversedAt === null || text(v.reversedAt, 40))
  )
    throw Error('finance_contract');
  return v;
}
export function validateFinancePage(v, entity) {
  if (
    !object(v) ||
    v.schema !== FINANCE_SCHEMA ||
    v.source !== 'local-finance' ||
    !Array.isArray(v.items) ||
    v.items.length > 100 ||
    !integer(v.total, v.items.length) ||
    !integer(v.limit, 1, 100) ||
    v.items.length > v.limit ||
    !(v.nextCursor === null || text(v.nextCursor, 2000)) ||
    !integer(v.revision)
  )
    throw Error('finance_page');
  const ids = new Set(),
    canonical = new Set();
  for (const row of v.items) {
    validateFinanceRecord(row, entity);
    if (ids.has(row.id)) throw Error('finance_duplicate');
    ids.add(row.id);
  }
  return v;
}
export function validateFinanceDashboard(v) {
  if (
    !object(v) ||
    v.schema !== FINANCE_SCHEMA ||
    v.source !== 'local-finance' ||
    !civilDate(v.today) ||
    !integer(v.revision) ||
    !Array.isArray(v.totals) ||
    v.totals.length > 6
  )
    throw Error('finance_dashboard');
  const seen = new Set();
  for (const row of v.totals) {
    if (
      !object(row) ||
      !Object.hasOwn(currencies, row.currency) ||
      !Object.hasOwn(directions, row.direction) ||
      seen.has(row.currency + row.direction)
    )
      throw Error('finance_totals');
    seen.add(row.currency + row.direction);
    for (const key of [
      'obligationCount',
      'amountMinor',
      'recordedMinor',
      'remainingMinor',
      'overdueMinor',
      'upcomingMinor',
      'undatedMinor',
    ])
      if (!integer(row[key])) throw Error('finance_totals');
  }
  for (const key of ['upcoming', 'overdue', 'undated']) validateFinancePage(v[key], 'obligation');
  return v;
}
export async function financeRead(api, method, params) {
  const r = await api('/api/finance-local/read', { method, params });
  const v = await r.json();
  if (!r.ok) {
    const e = Error(v.error ?? 'finance_unavailable');
    e.status = r.status;
    e.code = v.error;
    throw e;
  }
  return v;
}
export function dayRoute(hash) {
  const [path, raw = ''] = hash.replace(/^#/, '').split('?', 2),
    parts = path.split('/').filter(Boolean),
    q = new URLSearchParams(raw);
  const valid =
    parts.length === 1 && ['attention', 'agenda'].includes(parts[0]) && path === '/' + parts[0];
  const date = civilDate(q.get('date')) ? q.get('date') : today();
  return {
    valid,
    path,
    view: parts[0],
    date,
    mode: ['day', 'week', 'month'].includes(q.get('view')) ? q.get('view') : 'week',
    filter: ['today', 'upcoming', 'snoozed', 'all'].includes(q.get('filter'))
      ? q.get('filter')
      : 'today',
    source: ['task', 'obligation'].includes(q.get('source')) ? q.get('source') : '',
  };
}
export function dayHref(r, change = {}) {
  const x = { ...r, ...change };
  const p = new URLSearchParams();
  if (x.view === 'agenda') {
    p.set('date', x.date);
    p.set('view', x.mode);
  } else if (x.filter !== 'today') p.set('filter', x.filter);
  if (x.source) p.set('source', x.source);
  return '#/' + x.view + (p.size ? '?' + p : '');
}
export function boundedPlusDays(date, days) {
  try {
    return plusDays(date, days);
  } catch (error) {
    if (!civilDate(date) || !Number.isInteger(days)) throw error;
    return days < 0 ? '1900-01-01' : '2200-12-31';
  }
}
export function dayWindow(r) {
  if (!civilDate(r.date)) throw Error('day_date');
  if (r.mode === 'day') return { from: r.date, to: r.date };
  if (r.mode === 'week') {
    const from = weekStart(r.date);
    return { from, to: boundedPlusDays(from, 6) };
  }
  const first = r.date.slice(0, 7) + '-01',
    from = weekStart(first);
  return { from, to: boundedPlusDays(from, 41) };
}
export function effectiveSnooze(pref, sourceVersion, on) {
  return (
    object(pref) &&
    pref.sourceVersion === sourceVersion &&
    civilDate(pref.snoozedUntil) &&
    pref.snoozedUntil > on
  );
}
export function validateDay(v) {
  if (
    !object(v) ||
    v.schema !== DAY_SCHEMA ||
    !['home', 'attention', 'agenda'].includes(v.view) ||
    !civilDate(v.today) ||
    !civilDate(v.from) ||
    !civilDate(v.to) ||
    v.from > v.to ||
    !object(v.sources) ||
    !Array.isArray(v.items) ||
    v.items.length > 400 ||
    typeof v.truncated !== 'boolean'
  )
    throw Error('day_contract');
  const days = (Date.parse(v.to + 'T12:00:00Z') - Date.parse(v.from + 'T12:00:00Z')) / 86400000;
  if (days > 61) throw Error('day_window');
  for (const source of ['personal', 'finance']) {
    const s = v.sources[source];
    if (
      !object(s) ||
      !['available', 'unavailable', 'not_permitted', 'not_connected'].includes(s.status)
    )
      throw Error('day_source');
  }
  const ids = new Set(),
    canonical = new Set();
  for (const row of v.items) {
    if (
      !object(row) ||
      !text(row.id, 100) ||
      ids.has(row.id) ||
      !Object.hasOwn(sourceTypeLabels, row.sourceType) ||
      !UUID.test(row.sourceId) ||
      !integer(row.sourceVersion, 1) ||
      !text(row.title, 200) ||
      !nullableDate(row.plannedDate) ||
      !nullableDate(row.dueDate) ||
      typeof row.snoozed !== 'boolean'
    )
      throw Error('day_item');
    ids.add(row.id);
    const sourceKey = row.sourceType + ':' + row.sourceId;
    if (canonical.has(sourceKey)) throw Error('day_duplicate');
    canonical.add(sourceKey);
    if (v.sources[row.sourceType === 'task' ? 'personal' : 'finance'].status !== 'available')
      throw Error('day_source_item');
    const href =
      row.sourceType === 'task'
        ? '#/tasks/' + row.sourceId
        : financeHref('obligation', row.sourceId);
    if (row.href !== href) throw Error('day_href');
    if (
      row.sourceType === 'obligation' &&
      (!integer(row.remainingMinor) ||
        !Object.hasOwn(currencies, row.currency) ||
        !Object.hasOwn(directions, row.direction))
    )
      throw Error('day_money');
    if (row.preference !== null && row.preference !== undefined) {
      const pref = row.preference;
      if (
        !object(pref) ||
        !integer(pref.version, 1) ||
        !integer(pref.sourceVersion, 1) ||
        pref.sourceType !== row.sourceType ||
        pref.sourceId !== row.sourceId ||
        !nullableDate(pref.snoozedUntil)
      )
        throw Error('day_preference');
    }
    if (row.snoozed !== effectiveSnooze(row.preference, row.sourceVersion, v.today))
      throw Error('day_snooze');
  }
  return v;
}
export async function dayRead(api, params) {
  const r = await api('/api/day/read', params);
  const v = await r.json();
  if (!r.ok) {
    const e = Error(v.error ?? 'day_unavailable');
    e.status = r.status;
    e.code = v.error;
    throw e;
  }
  return validateDay(v);
}
export function itemDates(item) {
  const dates = [item.plannedDate, item.dueDate].filter(Boolean);
  return [...new Set(dates)];
}
const sameRecord = (a, b) =>
  object(a) &&
  object(b) &&
  Object.keys(a).length === Object.keys(b).length &&
  Object.keys(a).every((k) => a[k] === b[k]);
export function validateFinanceActionResult(value, action) {
  if (
    !object(value) ||
    !['ok', 'duplicate'].includes(value.outcome) ||
    ![200, 201].includes(value.status)
  )
    throw Error('finance_receipt');
  const record = validateFinanceRecord(value.record),
    obligation = validateFinanceRecord(value.obligation, 'obligation'),
    receipt = value.receipt;
  if (
    !object(receipt) ||
    receipt.id !== action.idempotency_key ||
    receipt.operation !== action.type ||
    receipt.entity !== record.entity ||
    receipt.entityId !== record.id ||
    receipt.obligationId !== obligation.id ||
    receipt.version !== record.version ||
    receipt.obligationVersion !== obligation.version ||
    receipt.savedAt !== record.updatedAt ||
    receipt.savedAt !== obligation.updatedAt
  )
    throw Error('finance_receipt');
  if (record.entity === 'obligation') {
    if (!sameRecord(record, obligation) || value.payment !== null) throw Error('finance_receipt');
    if (action.type === 'create_obligation') {
      if (
        record.version !== 1 ||
        !['title', 'direction', 'amountMinor', 'currency', 'dueDate', 'note'].every(
          (k) => record[k] === action[k],
        )
      )
        throw Error('finance_receipt');
    } else {
      if (record.id !== action.obligationId || record.version !== action.expectedVersion + 1)
        throw Error('finance_receipt');
      if (action.type === 'update_obligation') {
        if (!Object.entries(action.changes).every(([k, v]) => record[k] === v))
          throw Error('finance_receipt');
      } else if (action.type === 'set_obligation_archived') {
        if (record.archived !== action.archived) throw Error('finance_receipt');
      } else if (action.type === 'set_obligation_cancelled') {
        if (record.cancelled !== action.cancelled) throw Error('finance_receipt');
      } else throw Error('finance_receipt');
    }
  } else {
    validateFinanceRecord(value.payment, 'payment');
    if (
      !sameRecord(record, value.payment) ||
      record.obligationId !== obligation.id ||
      obligation.version !== action.expectedObligationVersion + 1
    )
      throw Error('finance_receipt');
    if (action.type === 'record_payment') {
      if (
        record.version !== 1 ||
        record.obligationId !== action.obligationId ||
        record.status !== 'recorded' ||
        !['amountMinor', 'currency', 'paidOn', 'note'].every((k) => record[k] === action[k])
      )
        throw Error('finance_receipt');
    } else if (action.type === 'reverse_payment') {
      if (
        record.id !== action.paymentId ||
        record.version !== action.expectedVersion + 1 ||
        record.status !== 'reversed' ||
        record.reversalReason !== action.reason
      )
        throw Error('finance_receipt');
    } else throw Error('finance_receipt');
  }
  return value;
}
export function validateDayActionResult(value, action) {
  if (
    !object(value) ||
    !['ok', 'duplicate'].includes(value.outcome) ||
    ![200, 201].includes(value.status)
  )
    throw Error('day_receipt');
  const pref = value.preference,
    r = value.receipt;
  if (
    !object(pref) ||
    !UUID.test(pref.id) ||
    pref.kind !== 'actionable' ||
    pref.source !== 'local-attention' ||
    pref.sourceType !== action.sourceType ||
    pref.sourceId !== action.sourceId ||
    pref.sourceVersion !== action.expectedSourceVersion ||
    pref.version !== action.expectedVersion + 1 ||
    pref.snoozedUntil !== action.until ||
    !text(pref.createdAt, 40) ||
    !text(pref.updatedAt, 40)
  )
    throw Error('day_receipt');
  if (
    !object(r) ||
    r.id !== action.idempotency_key ||
    r.preferenceId !== pref.id ||
    r.kind !== 'actionable' ||
    r.sourceType !== action.sourceType ||
    r.sourceId !== action.sourceId ||
    r.sourceVersion !== action.expectedSourceVersion ||
    r.operation !== action.type ||
    r.version !== pref.version ||
    r.savedAt !== pref.updatedAt
  )
    throw Error('day_receipt');
  return value;
}
