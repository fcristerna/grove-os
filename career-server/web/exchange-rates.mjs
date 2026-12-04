// The reference price of the dollar and the euro, and Cartera's total estimated in pesos.
// The price comes from a file that a separate program writes; this page only reads it
// through its own server. Nothing converted is ever stored: every estimate is computed
// here, from integers, each time the page is drawn.
import { civilDate, dateLabel, money } from './day-domain.mjs';

export const RATES_SCHEMA = 'grove-exchange-rates/v1';
const SOURCES = Object.freeze({
  USD: {
    source: 'banxico-fix',
    name: 'Dólar',
    from: 'Banco de México',
    rate: 'FIX',
    low: 80000,
    high: 600000,
  },
  EUR: {
    source: 'ecb-reference',
    name: 'Euro',
    from: 'Banco Central Europeo',
    rate: 'referencia',
    low: 80000,
    high: 700000,
  },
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

// One rounding, at the end: centavos × ten-thousandths, then half up to centavos.
export function estimate(parts, rates) {
  let total = 0n;
  for (const { currency, minor } of parts) {
    if (currency === 'MXN') total += BigInt(minor) * 10000n;
    else {
      const rate = rates?.rates?.[currency];
      if (!rate) return null;
      total += BigInt(minor) * BigInt(rate.perUnit);
    }
  }
  const value = (total + 5000n) / 10000n;
  return value <= BigInt(Number.MAX_SAFE_INTEGER) ? Number(value) : null;
}

// Dollar first, then euro, always in the same order.
const foreign = (rows) =>
  Object.keys(SOURCES).filter((c) => rows.some((r) => r.currency === c && r.minor > 0));

const notes = Object.freeze({
  old: 'Precio viejo',
  failed: 'No se pudo actualizar',
});

// Like the rest of the app, the year shows only when it is not the current one.
const dayText = (day, today) =>
  dateLabel(day, day.slice(0, 4) === today.slice(0, 4) ? {} : { year: 'numeric' });

function caption(E, currency, state, today) {
  const s = SOURCES[currency],
    line = E('p', {
      class: 'rates-rate',
      'data-currency': currency,
      'data-rate-state': state.kind,
      'data-rate-failed': String(state.failed),
    });
  if (state.rate) {
    line.append(
      E(
        'span',
        { class: 'rates-rate-value' },
        '1 ' + currency + ' = ' + rateText(state.rate.perUnit) + ' MXN',
      ),
      E(
        'span',
        { class: 'rates-rate-meta' },
        ' · ' +
          (currency === 'USD' ? 'FIX del ' : '') +
          dayText(state.rate.date, today) +
          ' · ' +
          s.from,
      ),
    );
    if (state.kind === 'old')
      line.append(' ', E('span', { class: 'rates-tag', 'data-tag': 'old' }, notes.old));
    if (state.failed)
      line.append(' ', E('span', { class: 'rates-tag', 'data-tag': 'failed' }, notes.failed));
  } else if (state.kind === 'absent') {
    line.append(
      E('span', { class: 'rates-rate-value' }, s.name + ': sin datos todavía.'),
      E('span', { class: 'rates-rate-meta' }, ' Se consulta al abrir Grove OS.'),
    );
  } else {
    line.append(
      E(
        'span',
        { class: 'rates-tag', 'data-tag': 'failed' },
        state.kind === 'unreadable' ? 'No se pudo leer' : 'No se pudo consultar',
      ),
      ' ',
      E('span', { class: 'rates-rate-value' }, 'el precio del ' + s.name.toLowerCase() + '.'),
    );
  }
  return line;
}

function help(E, states) {
  if (!states.some((s) => s.failed || s.kind === 'old' || s.kind === 'absent')) return null;
  return E(
    'p',
    { class: 'rates-rate-help' },
    'Para pedirlo, usa el acceso «Actualizar tipo de cambio».',
  );
}

const missingText = (list) =>
  'Falta el precio del ' +
  list.map((c) => SOURCES[c].name.toLowerCase()).join(' y del ') +
  ' para estimar este total.';

// Cartera: one estimate per direction that holds dollars or euros. Payable and
// receivable are never netted. Pesos alone add nothing, so then nothing is shown.
export function carteraEstimate({ E, dashboard, rates, today, directions }) {
  const rows = dashboard.totals.map((r) => ({
    direction: r.direction,
    currency: r.currency,
    minor: r.remainingMinor,
  }));
  const shown = Object.keys(directions).filter(
    (d) => foreign(rows.filter((r) => r.direction === d)).length,
  );
  if (!shown.length) return null;
  const used = foreign(rows),
    states = used.map((c) => standing(rates, c, today));
  let estimated = false;
  const items = shown.map((direction) => {
    const parts = rows.filter((r) => r.direction === direction && r.minor > 0),
      value = estimate(parts, rates);
    if (value !== null) estimated = true;
    const missing = foreign(parts).filter((c) => !rates?.rates?.[c]);
    return E(
      'li',
      { 'data-direction': direction },
      E('span', {}, directions[direction] + ', en pesos'),
      value === null
        ? E(
            'p',
            { class: 'rates-missing' },
            missing.length ? missingText(missing) : 'No se pudo estimar este total.',
          )
        : E('strong', {}, '≈ ' + money(value, 'MXN')),
    );
  });
  return E(
    'section',
    {
      class: 'rates-estimate',
      'aria-label': 'Total estimado en pesos',
      'data-exchange-estimate': '',
    },
    E('ul', { class: 'ops-money-totals' }, ...items),
    E(
      'div',
      { class: 'rates-rates' },
      ...used.map((c, i) => caption(E, c, states[i], today)),
      estimated
        ? E(
            'p',
            { class: 'rates-rate-note' },
            'Estimado con precio de referencia. Tu banco cobra otro.',
          )
        : null,
      help(E, states),
    ),
  );
}

// "Cartera del mes": only what is still missing this month, only when it holds dollars
// or euros. A line with the estimate and the price it used. On the Cartera page the
// price is already shown above it, so there (brief) only the line remains.
export function monthEstimate({ E, insights, rates, today, brief = false }) {
  const parts = insights.currencies
    .map((c) => ({ currency: c.currency, minor: c.dueInMonth.remainingMinor }))
    .filter((p) => p.minor > 0);
  const used = foreign(parts);
  if (!used.length) return null;
  const value = estimate(parts, rates),
    missing = used.filter((c) => !rates?.rates?.[c]);
  const states = used.map((c) => standing(rates, c, today));
  const note =
    value === null
      ? null
      : E(
          'p',
          { class: 'rates-rate-note' },
          'Estimado con precio de referencia. Tu banco cobra otro.',
        );
  return E(
    'div',
    { class: 'rates-month', 'data-exchange-estimate': '' },
    value === null
      ? E(
          'p',
          { class: 'rates-missing' },
          missing.length ? missingText(missing) : 'No se pudo estimar este total.',
        )
      : E(
          'p',
          { class: 'rates-month-total' },
          E('span', {}, 'Falta en pesos, estimado'),
          E('strong', {}, '≈ ' + money(value, 'MXN')),
        ),
    ...(brief ? [] : [...used.map((c, i) => caption(E, c, states[i], today)), note]),
  );
}
