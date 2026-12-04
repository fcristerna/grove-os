// The reference price of the dollar and the euro, and Cartera's total estimated in pesos.
// The price comes from a file that a separate program writes; this page only reads it
// through its own server. Nothing converted is ever stored: every estimate is computed
// here, from integers, each time the page is drawn.
import { civilDate, dateLabel, money } from './day-domain.mjs';

export const RATES_SCHEMA = 'grove-exchange-rates/v1';
const SOURCES = Object.freeze({
  USD: { source: 'banxico-fix', name: 'dólar', from: 'Banxico', low: 80000, high: 600000 },
  EUR: { source: 'ecb-reference', name: 'euro', from: 'BCE', low: 80000, high: 700000 },
});
const object = (v) => v !== null && typeof v === 'object' && !Array.isArray(v);
const keys = (v, list) =>
  object(v) && Object.keys(v).length === list.length && list.every((k) => Object.hasOwn(v, k));
const instant = (v) =>
  typeof v === 'string' && /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$/.test(v) && civilDate(v.slice(0, 10));

// The server checked the file; the page checks the answer again and believes nothing else.
export function validateRates(v) {
  const ok =
    keys(v, ['status', 'schema', 'state', 'rates', 'attempts']) &&
    v.status === 200 &&
    v.schema === RATES_SCHEMA &&
    ['available', 'absent', 'invalid'].includes(v.state) &&
    object(v.rates) &&
    object(v.attempts) &&
    Object.keys(v.rates).every((c) => Object.hasOwn(SOURCES, c)) &&
    Object.keys(v.attempts).every((c) => Object.hasOwn(SOURCES, c)) &&
    Object.entries(v.rates).every(
      ([c, r]) =>
        keys(r, ['perUnit', 'date', 'source', 'fetchedAt']) &&
        r.source === SOURCES[c].source &&
        Number.isSafeInteger(r.perUnit) &&
        r.perUnit >= SOURCES[c].low &&
        r.perUnit <= SOURCES[c].high &&
        civilDate(r.date) &&
        instant(r.fetchedAt),
    ) &&
    Object.values(v.attempts).every(
      (a) =>
        keys(a, ['at', 'result']) &&
        instant(a.at) &&
        typeof a.result === 'string' &&
        /^[a-z_]{2,32}$/.test(a.result),
    ) &&
    (v.state === 'available' || (!Object.keys(v.rates).length && !Object.keys(v.attempts).length));
  if (!ok) throw Error('exchange_rates');
  return v;
}

export async function readRates(api) {
  const response = await api('/api/exchange-rates'),
    value = await response.json();
  if (!response.ok) throw Error('exchange_rates');
  return validateRates(value);
}

const weekday = (day) => {
  const n = new Date(day + 'T12:00:00Z').getUTCDay();
  return n !== 0 && n !== 6;
};
const shift = (day, n) =>
  new Date(Date.parse(day + 'T12:00:00Z') + n * 86400000).toISOString().slice(0, 10);
const next = (day) => shift(day, 1);

// Monday to Friday after the price date, up to and including today, at most 15 counted.
function weekdaysAfter(from, today) {
  let count = 0;
  for (let day = next(from); day <= today && count < 15; day = next(day)) if (weekday(day)) count++;
  return count;
}

// What the page can say about one currency. A weekend or a holiday is not a failure.
// "Old": three or more weekdays passed between the price's date and today, so even
// two holidays in a row do not explain it. "Failed": the last attempt went wrong
// and a newer price could already exist (a weekday after the price's date).
export function standing(rates, currency, today) {
  if (rates === null || rates.state === 'invalid')
    return { kind: 'unreadable', failed: true, rate: null };
  const rate = rates.rates[currency] ?? null,
    attempt = rates.attempts[currency] ?? null;
  const attemptFailed = attempt !== null && attempt.result !== 'ok';
  if (rate === null)
    return { kind: attemptFailed ? 'unreachable' : 'absent', failed: attemptFailed, rate: null };
  const between = weekdaysAfter(rate.date, shift(today, -1)),
    behind = weekdaysAfter(rate.date, today);
  return { kind: between >= 3 ? 'old' : 'current', failed: attemptFailed && behind > 0, rate };
}

export function rateText(perUnit) {
  return Math.floor(perUnit / 10000) + '.' + String(perUnit % 10000).padStart(4, '0');
}

// The exact sum, in ten-thousandths of a centavo, from integers only. null if a price is missing.
function exact(parts, rates) {
  let total = 0n;
  for (const { currency, minor } of parts) {
    if (currency === 'MXN') total += BigInt(minor) * 10000n;
    else {
      const rate = rates?.rates?.[currency];
      if (!rate) return null;
      total += BigInt(minor) * BigInt(rate.perUnit);
    }
  }
  return total;
}
const rounded = (total, unit) => {
  if (total === null) return null;
  const value = (total + unit / 2n) / unit;
  return value <= BigInt(Number.MAX_SAFE_INTEGER) ? Number(value) : null;
};
// One rounding, at the end, half up: to centavos, or to whole pesos for what is shown.
// An estimate shown to the centavo would claim a precision it does not have.
export const estimate = (parts, rates) => rounded(exact(parts, rates), 10000n);
export const estimatePesos = (parts, rates) => rounded(exact(parts, rates), 1000000n);
const pesos = (value) =>
  '≈ ' + new Intl.NumberFormat('es-MX', { maximumFractionDigits: 0 }).format(value) + ' MXN';

// Dollar first, then euro, always in the same order.
const foreign = (rows) =>
  Object.keys(SOURCES).filter((c) => rows.some((r) => r.currency === c && r.minor > 0));

// Like the rest of the app, the year shows only when it is not the current one.
const dayText = (day, today) =>
  dateLabel(day, day.slice(0, 4) === today.slice(0, 4) ? {} : { year: 'numeric' });
const tag = (E, kind, text) => E('span', { class: 'rates-tag', 'data-tag': kind }, text);

// The price, in one quiet line: "Estimado · dólar a 19.6772 · euro a 21.2791 · 3 dic ·
// Banxico y BCE". The date shows once when both prices share it. Below it, only when
// something is off, one row: a tag per kind of problem (naming the currency only when
// the other one is fine; an old price is not also tagged as "could not update") and how
// to ask for the price again. "Sin datos" has no tag: the missing total already says it.
function priceInfo(E, used, rates, today) {
  const states = used.map((c) => [c, standing(rates, c, today)]),
    known = states.filter(([, s]) => s.rate);
  const out = [],
    seg = (text) => E('span', { class: 'rates-seg' }, text);
  if (known.length) {
    const shared = new Set(known.map(([, s]) => s.rate.date)).size === 1;
    const line = E('p', { class: 'rates-price' }, 'Estimado');
    for (const [c, s] of known) {
      const item = E(
        'span',
        {
          class: 'rates-rate',
          'data-currency': c,
          'data-rate-state': s.kind,
          'data-rate-failed': String(s.failed),
        },
        E(
          'span',
          { class: 'rates-rate-value' },
          SOURCES[c].name + ' a ' + rateText(s.rate.perUnit),
        ),
      );
      if (!shared) item.append(' ', seg('del ' + dayText(s.rate.date, today)));
      line.append(' · ', item);
    }
    if (shared) line.append(' · ', seg(dayText(known[0][1].rate.date, today)));
    line.append(' · ', seg(known.map(([c]) => SOURCES[c].from).join(' y ')));
    out.push(line);
  }
  const kind = (list, whole, part) =>
    !list.length
      ? []
      : [
          list.length === used.length
            ? whole
            : part + ' ' + list.map(([c]) => 'el ' + SOURCES[c].name).join(' y '),
        ];
  const tags = states.some(([, s]) => s.kind === 'unreadable')
    ? [tag(E, 'failed', 'No se pudo leer el tipo de cambio')]
    : [
        ...kind(
          known.filter(([, s]) => s.kind === 'old'),
          'Precio viejo',
          'Precio viejo de',
        ).map((text) => tag(E, 'old', text.replace('de el ', 'del '))),
        ...kind(
          known.filter(([, s]) => s.failed && s.kind !== 'old'),
          'No se pudo actualizar',
          'No se pudo actualizar',
        ).map((text) => tag(E, 'failed', text)),
        ...kind(
          states.filter(([, s]) => s.kind === 'unreachable'),
          'No se pudo consultar el tipo de cambio',
          'No se pudo consultar',
        ).map((text) => tag(E, 'failed', text)),
      ];
  if (tags.length || states.some(([, s]) => !s.rate))
    out.push(
      E(
        'p',
        { class: 'rates-problems' },
        ...tags.flatMap((node) => [node, ' ']),
        E(
          'span',
          { class: 'rates-rate-help' },
          'Puedes pedirlo con el acceso «Actualizar tipo de cambio».',
        ),
      ),
    );
  return out;
}

const missingText = (list) =>
  'Falta el precio del ' + list.map((c) => SOURCES[c].name).join(' y del ') + '.';
const ORDER = ['MXN', 'USD', 'EUR'];
const plural = (n) => (n === 1 ? '1 registro' : n + ' registros');

// Cartera's summary. Pesos alone keep the usual one. With dollars or euros it is grouped
// by direction, never netted: the total in pesos leads (estimated, so "≈" and whole
// pesos; exact when that direction is all in pesos), and the real amounts follow in one
// small line. Below, the price it used.
export function carteraSummary({ E, dashboard, rates, today, directions, usual }) {
  if (!usual) return usual;
  const rows = dashboard.totals.map((r) => ({
    direction: r.direction,
    currency: r.currency,
    minor: r.remainingMinor,
    count: r.obligationCount,
  }));
  const used = foreign(rows);
  if (!used.length) return usual;
  const items = Object.keys(directions)
    .filter((d) => rows.some((r) => r.direction === d))
    .map((direction) => {
      const own = rows
        .filter((r) => r.direction === direction)
        .sort((a, b) => ORDER.indexOf(a.currency) - ORDER.indexOf(b.currency));
      const parts = own.filter((r) => r.minor > 0),
        mine = foreign(parts),
        value = mine.length ? estimatePesos(parts, rates) : null;
      const head = !mine.length
        ? E(
            'strong',
            {},
            own.length === 1
              ? money(own[0].minor, own[0].currency)
              : own.map((r) => money(r.minor, r.currency)).join(' · '),
          )
        : value === null
          ? E('p', { class: 'rates-missing' }, missingText(mine.filter((c) => !rates?.rates?.[c])))
          : E('strong', {}, pesos(value));
      const detail = [
        ...(mine.length ? parts.map((r) => money(r.minor, r.currency)) : []),
        plural(own.reduce((n, r) => n + r.count, 0)),
      ];
      return E(
        'li',
        { 'data-direction': direction },
        E('span', {}, directions[direction]),
        head,
        E(
          'small',
          {},
          ...detail.flatMap((text, i) => [
            ...(i ? [' · '] : []),
            E('span', { class: 'rates-seg' }, text),
          ]),
        ),
      );
    });
  return E(
    'section',
    {
      class: 'ops-finance-summary rates-summary',
      'aria-label': 'Totales pendientes',
      'data-exchange-estimate': '',
    },
    E('ul', { class: 'ops-money-totals' }, ...items),
    ...priceInfo(E, used, rates, today),
  );
}

// Inicio, "Cartera del mes": only what is still missing this month, only when it holds
// dollars or euros, all of it in pesos. The Cartera page does not use it.
export function monthEstimate({ E, insights, rates, today }) {
  const parts = insights.currencies
    .map((c) => ({ currency: c.currency, minor: c.dueInMonth.remainingMinor }))
    .filter((p) => p.minor > 0);
  const used = foreign(parts);
  if (!used.length) return null;
  const value = estimatePesos(parts, rates);
  return E(
    'div',
    { class: 'rates-month', 'data-exchange-estimate': '' },
    E(
      'div',
      { class: 'rates-month-total' },
      E('span', {}, 'Falta en total'),
      value === null
        ? E('p', { class: 'rates-missing' }, missingText(used.filter((c) => !rates?.rates?.[c])))
        : E('strong', {}, pesos(value)),
    ),
    ...priceInfo(E, used, rates, today),
  );
}
