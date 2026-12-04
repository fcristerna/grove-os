// Tests of the page side of the exchange rates (exchange-rates.mjs) with fictional values. No DOM, no network.
//   node --test demos/os-lab/exchange-rates/tests/rates_view.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  validateRates,
  standing,
  estimate,
  estimatePesos,
  rateText,
  carteraSummary,
  monthEstimate,
} from '../../career-server/web/exchange-rates.mjs';

const at = '2026-12-03T18:30:00Z';
const usd = (date = '2026-12-03', perUnit = 196772) => ({
  perUnit,
  date,
  source: 'banxico-fix',
  fetchedAt: at,
});
const eur = (date = '2026-12-03', perUnit = 212791) => ({
  perUnit,
  date,
  source: 'ecb-reference',
  fetchedAt: at,
});
const answer = (
  rates = { USD: usd(), EUR: eur() },
  attempts = { USD: { at, result: 'ok' }, EUR: { at, result: 'ok' } },
  state = 'available',
) => ({ status: 200, schema: 'grove-exchange-rates/v1', state, rates, attempts });

// A tiny element builder: enough to read the text and the attributes back.
const E = (tag, attrs = {}, ...children) => {
  const node = {
    tag,
    attrs: { ...attrs },
    children: children.filter((c) => c !== null && c !== undefined && c !== false),
  };
  node.append = (...more) => node.children.push(...more);
  return node;
};
const text = (node) =>
  node === null ? '' : typeof node === 'string' ? node : node.children.map(text).join('');
const find = (node, predicate, out = []) => {
  if (node && typeof node === 'object') {
    if (predicate(node)) out.push(node);
    node.children.forEach((c) => find(c, predicate, out));
  }
  return out;
};
const directions = { payable: 'Por pagar', receivable: 'Por recibir' };
const row = (direction, currency, remainingMinor) => ({
  direction,
  currency,
  remainingMinor,
  obligationCount: 1,
  amountMinor: remainingMinor,
  recordedMinor: 0,
  overdueMinor: 0,
  upcomingMinor: 0,
  undatedMinor: remainingMinor,
});

test('accepts only an exact answer', () => {
  assert.equal(validateRates(answer()).state, 'available');
  assert.equal(validateRates(answer({}, {}, 'absent')).state, 'absent');
  const bad = [
    null,
    [],
    {},
    { ...answer(), extra: 1 },
    { ...answer(), status: 503 },
    { ...answer(), schema: 'x' },
    { ...answer(), state: 'old' },
    answer({ GBP: usd() }),
    answer({ USD: { ...usd(), perUnit: 1 } }),
    answer({ USD: { ...usd(), perUnit: 196772.5 } }),
    answer({ USD: { ...usd(), perUnit: '196772' } }),
    answer({ USD: { ...usd(), source: 'ecb-reference' } }),
    answer({ USD: { ...usd(), date: '2026-02-30' } }),
    answer({ USD: { ...usd(), extra: 1 } }),
    answer(undefined, { USD: { at, result: '<b>x</b>' } }),
    answer(undefined, { USD: { at: 'now', result: 'ok' } }),
    answer({ USD: usd() }, {}, 'invalid'),
  ];
  for (const value of bad)
    assert.throws(() => validateRates(value), /exchange_rates/, JSON.stringify(value));
});

test('a weekend or a holiday is not a failure', () => {
  const offline = (date, rate = usd(date)) =>
    answer({ USD: rate }, { USD: { at, result: 'offline' } });
  // Friday's price on Saturday and Sunday, with no internet: current, no failure.
  assert.deepEqual(standing(offline('2026-12-04'), 'USD', '2026-12-05'), {
    kind: 'current',
    failed: false,
    rate: usd('2026-12-04'),
  });
  assert.deepEqual(standing(offline('2026-12-04'), 'USD', '2026-12-06'), {
    kind: 'current',
    failed: false,
    rate: usd('2026-12-04'),
  });
  // Monday: a newer price could exist, so a failed attempt shows.
  assert.equal(standing(offline('2026-12-04'), 'USD', '2026-12-07').failed, true);
  assert.equal(standing(answer({ USD: usd('2026-12-04') }), 'USD', '2026-12-07').failed, false);
  // Two holidays in a row (Thursday and Friday): Wednesday's price is not old on Monday.
  assert.equal(standing(answer({ USD: usd('2026-12-02') }), 'USD', '2026-12-07').kind, 'current');
  // Three weekdays without a newer price: old.
  assert.equal(standing(answer({ USD: usd('2026-12-02') }), 'USD', '2026-12-08').kind, 'old');
  assert.equal(standing(answer({ USD: usd('2026-11-20') }), 'USD', '2026-12-03').kind, 'old');
});

test('no data, failed and unreadable stay apart', () => {
  assert.equal(standing(answer({}, {}, 'absent'), 'USD', '2026-12-03').kind, 'absent');
  assert.deepEqual(standing(answer({}, { USD: { at, result: 'timeout' } }), 'USD', '2026-12-03'), {
    kind: 'unreachable',
    failed: true,
    rate: null,
  });
  assert.deepEqual(standing(answer({}, {}, 'invalid'), 'USD', '2026-12-03'), {
    kind: 'unreadable',
    failed: true,
    rate: null,
  });
  assert.deepEqual(standing(null, 'EUR', '2026-12-03'), {
    kind: 'unreadable',
    failed: true,
    rate: null,
  });
});

test('the estimate rounds once, from integers', () => {
  assert.equal(rateText(196772), '19.6772');
  assert.equal(rateText(200005), '20.0005');
  const rates = answer();
  // 1,000.00 USD × 19.6772 = 19,677.20 MXN; plus 500.50 MXN.
  assert.equal(
    estimate(
      [
        { currency: 'USD', minor: 100000 },
        { currency: 'MXN', minor: 50050 },
      ],
      rates,
    ),
    1967720 + 50050,
  );
  // 0.01 USD × 19.6772 = 0.196772 → 0.20 MXN; three of them round once: 0.590316 → 0.59.
  assert.equal(estimate([{ currency: 'USD', minor: 1 }], rates), 20);
  assert.equal(
    estimate(
      [
        { currency: 'USD', minor: 1 },
        { currency: 'USD', minor: 1 },
        { currency: 'USD', minor: 1 },
      ],
      rates,
    ),
    59,
  );
  assert.equal(estimate([{ currency: 'EUR', minor: 1 }], answer({}, {})), null);
  assert.equal(estimate([{ currency: 'USD', minor: Number.MAX_SAFE_INTEGER }], rates), null);
  // What is shown is whole pesos, rounded once from the exact sum, half up.
  assert.equal(estimatePesos([{ currency: 'USD', minor: 45000 }], rates), 8855);
  assert.equal(estimatePesos([{ currency: 'MXN', minor: 1050 }], rates), 11);
  assert.equal(estimatePesos([{ currency: 'MXN', minor: 1049 }], rates), 10);
  // 0.05 USD × 9.9000 = 0.495 MXN: 0 pesos. Rounding to centavos first (0.50) would give 1.
  const nine = answer({ USD: usd('2026-12-03', 99000) });
  assert.equal(estimate([{ currency: 'USD', minor: 5 }], nine), 50);
  assert.equal(estimatePesos([{ currency: 'USD', minor: 5 }], nine), 0);
});

const usual = { tag: 'usual' };
const summary = (totals, rates, today = '2026-12-03') =>
  carteraSummary({ E, dashboard: { totals }, rates, today, directions, usual });
const tags = (node) => find(node, (n) => n.attrs?.class === 'rates-tag').map(text);

test('Cartera keeps its usual summary when everything is in pesos', () => {
  assert.equal(
    summary([row('payable', 'MXN', 120000), row('receivable', 'MXN', 50000)], answer()),
    usual,
  );
  assert.equal(summary([row('payable', 'USD', 0)], answer()), usual);
  assert.equal(
    carteraSummary({
      E,
      dashboard: { totals: [] },
      rates: answer(),
      today: '2026-12-03',
      directions,
      usual: null,
    }),
    null,
  );
});

test('Cartera groups by direction, never netted, with the total in whole pesos first', () => {
  const section = summary(
    [
      row('payable', 'MXN', 1250000),
      row('payable', 'USD', 45000),
      row('receivable', 'EUR', 120000),
      row('receivable', 'MXN', 0),
    ],
    answer(),
  );
  assert.equal(section.attrs.class, 'ops-finance-summary rates-summary');
  const items = find(section, (n) => n.tag === 'li');
  assert.deepEqual(
    items.map((n) => n.attrs['data-direction']),
    ['payable', 'receivable'],
  );
  // 12,500.00 + 450.00 × 19.6772 = 21,354.74 → ≈ 21,355; the real amounts follow, pesos first.
  assert.equal(text(items[0]), 'Por pagar≈ 21,355 MXN12,500.00 MXN · 450.00 USD · 2 registros');
  // 1,200.00 × 21.2791 = 25,534.92 → ≈ 25,535; an empty amount is not listed.
  assert.equal(text(items[1]), 'Por recibir≈ 25,535 MXN1,200.00 EUR · 2 registros');
  const all = text(section);
  // One quiet line: the word "Estimado", each price, the shared date, the sources.
  assert.ok(
    all.endsWith('Estimado · dólar a 19.6772 · euro a 21.2791 · 3 dic · Banxico y BCE'),
    all,
  );
  assert.deepEqual(
    find(section, (n) => n.tag === 'p').map((n) => n.attrs.class),
    ['rates-price'],
  );
  assert.doesNotMatch(all, /Actualizar tipo de cambio|viejo|No se pudo|Tu banco|en pesos/);
});

test('a direction all in pesos stays exact next to an estimated one', () => {
  const section = summary(
    [row('payable', 'USD', 45000), row('receivable', 'MXN', 300000)],
    answer(),
  );
  const items = find(section, (n) => n.tag === 'li');
  assert.equal(text(items[0]), 'Por pagar≈ 8,855 MXN450.00 USD · 1 registro');
  assert.equal(text(items[1]), 'Por recibir3,000.00 MXN1 registro');
  assert.ok(text(section).endsWith('Estimado · dólar a 19.6772 · 3 dic · Banxico'));
});

test('each price says its own date when they differ', () => {
  const section = summary(
    [row('payable', 'USD', 45000), row('receivable', 'EUR', 120000)],
    answer({ USD: usd('2026-12-02'), EUR: eur() }),
  );
  assert.ok(
    text(section).endsWith(
      'Estimado · dólar a 19.6772 del 2 dic · euro a 21.2791 del 3 dic · Banxico y BCE',
    ),
    text(section),
  );
});

test('a missing price gives no total for that direction, and says what is missing', () => {
  const totals = [row('payable', 'USD', 45000), row('receivable', 'EUR', 120000)];
  const section = summary(
    totals,
    answer({ EUR: eur() }, { USD: { at, result: 'offline' }, EUR: { at, result: 'ok' } }),
  );
  const items = find(section, (n) => n.tag === 'li');
  assert.equal(text(items[0]), 'Por pagarFalta el precio del dólar.450.00 USD · 1 registro');
  assert.match(text(items[1]), /≈ 25,535 MXN/);
  assert.match(text(section), /Estimado · euro a 21\.2791 · 3 dic · BCE/);
  assert.deepEqual(tags(section), ['No se pudo consultar el dólar']);
  assert.deepEqual(
    find(section, (n) => n.tag === 'p' && n.attrs.class !== 'rates-missing').map(
      (n) => n.attrs.class,
    ),
    ['rates-price', 'rates-problems'],
  );
  assert.match(text(section), /Puedes pedirlo con el acceso «Actualizar tipo de cambio»\./);
  // Unreadable: said once, not per currency, and no price line.
  const none = summary(totals, null);
  assert.deepEqual(tags(none), ['No se pudo leer el tipo de cambio']);
  assert.doesNotMatch(text(none), /Estimado|≈/);
  // No data yet: only the missing totals, in quiet text, and how to ask for it. No tag.
  const absent = summary(totals, answer({}, {}, 'absent'));
  assert.match(
    text(absent),
    /Falta el precio del dólar\..*Falta el precio del euro\..*Puedes pedirlo/,
  );
  assert.deepEqual(tags(absent), []);
  assert.deepEqual(
    find(absent, (n) => n.tag === 'p' && n.attrs.class !== 'rates-missing').map(
      (n) => n.attrs.class,
    ),
    ['rates-problems'],
  );
});

test('one tag per problem, in words', () => {
  const usdOnly = [row('payable', 'USD', 45000)],
    both = [row('payable', 'USD', 45000), row('receivable', 'EUR', 120000)];
  // Old, and the update failed: one tag, "Precio viejo". The line stays clean.
  const old = summary(
    usdOnly,
    answer({ USD: usd('2026-11-26') }, { USD: { at, result: 'offline' } }),
  );
  assert.deepEqual(tags(old), ['Precio viejo']);
  assert.match(text(old), /≈ 8,855 MXN/);
  assert.match(
    text(old),
    /Estimado · dólar a 19\.6772 · 26 nov · BanxicoPrecio viejo Puedes pedirlo/,
  );
  // Both old: still one tag.
  assert.deepEqual(
    tags(
      summary(
        both,
        answer(
          { USD: usd('2026-11-26'), EUR: eur('2026-11-26') },
          { USD: { at, result: 'offline' }, EUR: { at, result: 'offline' } },
        ),
      ),
    ),
    ['Precio viejo'],
  );
  // Only one of them old: the tag names it.
  const one = summary(both, answer({ USD: usd('2026-11-26'), EUR: eur() }));
  assert.deepEqual(tags(one), ['Precio viejo del dólar']);
  assert.match(text(one), /dólar a 19\.6772 del 26 nov · euro a 21\.2791 del 3 dic/);
  // A recent price whose update failed on Monday: "No se pudo actualizar".
  assert.deepEqual(
    tags(
      summary(
        usdOnly,
        answer({ USD: usd('2026-12-04') }, { USD: { at, result: 'offline' } }),
        '2026-12-07',
      ),
    ),
    ['No se pudo actualizar'],
  );
});

test('Inicio converts only what is still missing this month, all of it', () => {
  const month = (currency, amountMinor, paidMinor) => ({
    currency,
    dueInMonth: { count: 1, amountMinor, paidMinor, remainingMinor: amountMinor - paidMinor },
    paidInMonthMinor: paidMinor,
    overdueMinor: 0,
    overdueCount: 0,
  });
  assert.equal(
    monthEstimate({
      E,
      insights: { currencies: [month('MXN', 300000, 100000)] },
      rates: answer(),
      today: '2026-12-03',
    }),
    null,
  );
  assert.equal(
    monthEstimate({
      E,
      insights: { currencies: [month('USD', 30000, 30000)] },
      rates: answer(),
      today: '2026-12-03',
    }),
    null,
  );
  const line = monthEstimate({
    E,
    insights: { currencies: [month('MXN', 300000, 100000), month('USD', 30000, 10000)] },
    rates: answer(),
    today: '2026-12-03',
  });
  // 2,000.00 + 200.00 × 19.6772 = 2,000.00 + 3,935.44 = 5,935.44 → ≈ 5,935
  assert.equal(text(line), 'Falta en total≈ 5,935 MXNEstimado · dólar a 19.6772 · 3 dic · Banxico');
  // A price from another year says its year.
  assert.match(
    text(summary([row('payable', 'USD', 100)], answer({ USD: usd('2026-12-31') }), '2027-01-04')),
    /dólar a 19\.6772 · 31 dic 2026 · Banxico/,
  );
});
