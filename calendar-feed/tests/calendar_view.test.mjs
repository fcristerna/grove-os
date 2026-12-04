// Tests of the page side of the calendar (calendar.mjs) with invented events. No DOM, no network.
//   node --test demos/os-lab/calendar-feed/tests/calendar_view.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  validateCalendar,
  eventsByDay,
  timeText,
  standing,
  agendaNote,
  agendaEvent,
  todayBlock,
  connected,
  calendarInfo,
} from '../../career-server/web/calendar.mjs';

const P = 'e0a1b2c3d4e5f601',
  F = 'e0a1b2c3d4e5f602';
const now = new Date('2026-12-03T18:30:00Z'),
  at = '2026-12-03T18:00:00Z';
const cal = (id, name, extra = {}) => ({
  id,
  name,
  fetchedAt: at,
  from: '2026-11-26',
  to: '2027-03-03',
  skipped: 0,
  truncated: false,
  lastAttempt: { at, result: 'ok' },
  ...extra,
});
const fresh = (id) => ({
  id,
  name: null,
  fetchedAt: null,
  from: null,
  to: null,
  skipped: 0,
  truncated: false,
  lastAttempt: null,
});
const ev = (title, start, end, allDay = false, calendar = P) => ({
  title,
  start,
  end,
  allDay,
  calendar,
});
const answer = (calendars = [cal(P, 'Personal')], events = [], state = 'available') => ({
  status: 200,
  schema: 'grove-calendar/v1',
  state,
  calendars,
  events,
});

const E = (tag, attrs = {}, ...children) => ({
  tag,
  attrs: { ...attrs },
  children: children.filter((c) => c !== null && c !== undefined && c !== false),
});
const link = (label, href, cls) => E('a', { href, class: cls }, label);
const text = (node) =>
  node === null ? '' : typeof node === 'string' ? node : node.children.map(text).join('');
const find = (node, predicate, out = []) => {
  if (node && typeof node === 'object') {
    if (predicate(node)) out.push(node);
    node.children.forEach((c) => find(c, predicate, out));
  }
  return out;
};

test('accepts only an exact answer', () => {
  assert.equal(validateCalendar(answer()).state, 'available');
  assert.equal(validateCalendar(answer([], [], 'not_connected')).state, 'not_connected');
  assert.equal(validateCalendar(answer([], [], 'invalid')).state, 'invalid');
  assert.equal(validateCalendar(answer([fresh(P)])).calendars[0].name, null);
  assert.equal(
    validateCalendar(answer(undefined, [ev('Viaje', '2026-12-08', '2026-12-11', true)])).events
      .length,
    1,
  );
  const six = ['0', '1', '2', '3', '4', '5'].map((n) => cal('e0a1b2c3d4e5f60' + n, 'C' + n));
  const bad = [
    null,
    [],
    {},
    { ...answer(), extra: 1 },
    { ...answer(), status: 503 },
    { ...answer(), schema: 'x' },
    { ...answer(), state: 'old' },
    answer(six),
    answer([cal(P, 'A'), cal(P, 'B')]),
    answer([{ ...cal(P, 'A'), address: 'https://calendar.google.com/x' }]),
    answer([cal('E0A1B2C3D4E5F601', 'A')]),
    answer([cal(P, '')]),
    answer([cal(P, 'N'.repeat(81))]),
    answer([cal(P, 'A', { from: '2027-01-01', to: '2026-01-01' })]),
    answer([cal(P, 'A', { fetchedAt: 'ayer' })]),
    answer([cal(P, 'A', { skipped: -1 })]),
    answer([cal(P, 'A', { lastAttempt: { at, result: '<b>' } })]),
    answer([{ ...fresh(P), name: 'A' }]),
    answer([cal(P, 'A')], [], 'not_connected'),
    answer([], [ev('X', '2026-12-04', '2026-12-05', true)], 'invalid'),
    answer(undefined, [ev('X', '2026-12-04T10:00', '2026-12-04T11:00', false, F)]),
    answer(undefined, [ev('', '2026-12-04', '2026-12-05', true)]),
    answer(undefined, [ev('X', '2026-12-04', '2026-12-04', true)]),
    answer(undefined, [ev('X', '2026-12-04T24:00', '2026-12-04T25:00')]),
    answer(undefined, [ev('X', '2026-12-04T11:00', '2026-12-04T10:00')]),
    answer(undefined, [ev('X', '2026-02-30', '2026-03-01', true)]),
    answer(undefined, [{ ...ev('X', '2026-12-04', '2026-12-05', true), location: 'Calle 1' }]),
    answer(undefined, [ev('T'.repeat(201), '2026-12-04', '2026-12-05', true)]),
  ];
  for (const value of bad)
    assert.throws(() => validateCalendar(value), /calendar/, JSON.stringify(value)?.slice(0, 160));
});

test('events fall on their days, all-day first, then by time', () => {
  const value = answer(
    [cal(P, 'Personal'), cal(F, 'Familia')],
    [
      ev('Dentista', '2026-12-03T16:30', '2026-12-03T17:15'),
      ev('Llamada', '2026-12-03T10:00', '2026-12-03T10:45'),
      ev('Viaje', '2026-12-08', '2026-12-11', true),
      ev('Cumpleaños', '2026-12-03', '2026-12-04', true, F),
      ev('Muy lejos', '2027-01-20T10:00', '2027-01-20T11:00'),
      ev('Noche', '2026-12-09T22:00', '2026-12-10T01:00'),
    ],
  );
  const days = eventsByDay(value, '2026-12-01', '2026-12-31');
  assert.deepEqual(
    days.get('2026-12-03').map((e) => e.title),
    ['Cumpleaños', 'Llamada', 'Dentista'],
  );
  // An all-day event covers every day up to the day before its end; a timed one shows on its start day.
  assert.deepEqual(
    ['2026-12-08', '2026-12-09', '2026-12-10', '2026-12-11'].map((d) =>
      (days.get(d) ?? []).map((e) => e.title),
    ),
    [['Viaje'], ['Viaje', 'Noche'], ['Viaje'], []],
  );
  assert.equal(days.has('2027-01-20'), false);
  assert.deepEqual([...eventsByDay(value, '2026-12-09', '2026-12-09').keys()], ['2026-12-09']);
  assert.equal(eventsByDay(answer([], [], 'invalid'), '2026-12-01', '2026-12-31').size, 0);
  assert.equal(eventsByDay(null, '2026-12-01', '2026-12-31').size, 0);
});

test('times read like a clock, in Spanish', () => {
  assert.equal(timeText(ev('X', '2026-12-04', '2026-12-05', true)), 'Todo el día');
  assert.equal(timeText(ev('X', '2026-12-04T10:00', '2026-12-04T10:45')), '10:00–10:45\u00a0a.m.');
  assert.equal(
    timeText(ev('X', '2026-12-04T09:00', '2026-12-04T13:00')),
    '9:00\u00a0a.m.\u2009–\u20091:00\u00a0p.m.',
  );
  assert.equal(timeText(ev('X', '2026-12-04T09:00', '2026-12-04T09:00')), '9:00\u00a0a.m.');
  assert.equal(
    timeText(ev('X', '2026-12-04T22:00', '2026-12-05T01:00')),
    '10:00\u00a0p.m.\u2009–\u20095 dic, 1:00\u00a0a.m.',
  );
});

test('each problem is one tag in words', () => {
  assert.deepEqual(standing(null, now), { kind: 'none', problems: [] });
  assert.deepEqual(standing(answer([], [], 'not_connected'), now), { kind: 'none', problems: [] });
  assert.equal(standing(answer(), now).kind, 'current');
  assert.deepEqual(standing(answer([], [], 'invalid'), now).problems, [
    { tag: 'failed', text: 'No se pudo leer tu calendario' },
  ]);
  assert.deepEqual(standing(answer([fresh(P)]), now).problems, [
    { tag: 'pending', text: 'Aún sin consultar' },
  ]);
  assert.deepEqual(
    standing(answer([{ ...fresh(P), lastAttempt: { at, result: 'offline' } }]), now).problems,
    [{ tag: 'failed', text: 'No se pudo consultar' }],
  );
  assert.deepEqual(
    standing(answer([{ ...fresh(P), lastAttempt: { at, result: 'address_rejected' } }]), now)
      .problems,
    [{ tag: 'failed', text: 'Google rechazó la dirección', help: true }],
  );
  // A failed update keeps the last events: the time they were read is what counts.
  assert.deepEqual(
    standing(answer([cal(P, 'Personal', { lastAttempt: { at, result: 'timeout' } })]), now)
      .problems,
    [{ tag: 'failed', text: 'No se pudo actualizar' }],
  );
  // Old: more than 36 hours without a good read. The day is Mazatlán's.
  const old = cal(P, 'Personal', {
    fetchedAt: '2026-12-02T05:00:00Z',
    lastAttempt: { at, result: 'offline' },
  });
  assert.deepEqual(standing(answer([old]), now).problems, [
    { tag: 'old', text: 'Sin actualizar desde el 1 dic' },
  ]);
  const oldRejected = cal(P, 'Personal', {
    fetchedAt: '2026-12-02T05:00:00Z',
    lastAttempt: { at, result: 'address_rejected' },
  });
  assert.deepEqual(
    standing(answer([oldRejected]), now).problems.map((p) => p.tag),
    ['failed', 'old'],
  );
  assert.equal(
    standing(answer([cal(P, 'Personal', { fetchedAt: '2026-12-02T07:00:00Z' })]), now).kind,
    'current',
  );
  // With more than one calendar, each problem says which.
  assert.deepEqual(standing(answer([cal(P, 'Personal'), { ...fresh(F) }]), now).problems, [
    { tag: 'pending', text: 'Aún sin consultar (calendario nuevo)' },
  ]);
  assert.deepEqual(
    standing(
      answer([
        cal(P, 'Personal', { lastAttempt: { at, result: 'address_rejected' } }),
        cal(F, 'Familia'),
      ]),
      now,
    ).problems,
    [{ tag: 'failed', text: 'Google rechazó la dirección (Personal)', help: true }],
  );
});

test('Agenda says where the events come from, quietly', () => {
  const window = { from: '2026-11-30', to: '2026-12-06', now };
  assert.equal(agendaNote({ E, calendar: answer([], [], 'not_connected'), ...window }), null);
  assert.equal(agendaNote({ E, calendar: null, ...window }), null);
  assert.equal(
    text(
      agendaNote({
        E,
        calendar: answer([cal(P, 'Personal'), cal(F, 'Familia')], [], 'examples'),
        ...window,
      }),
    ),
    'Eventos de ejemplo',
  );
  const two = agendaNote({
    E,
    calendar: answer([cal(P, 'Personal'), cal(F, 'Familia')]),
    ...window,
  });
  assert.equal(text(two), 'Google Calendar: Personal y Familia · actualizado 11:00 a.m.');
  assert.equal(find(two, (n) => n.attrs?.class === 'cal-problems').length, 0);
  // Out of the fetched window, it says which days it brings.
  assert.match(
    text(agendaNote({ E, calendar: answer(), from: '2027-02-22', to: '2027-04-04', now })),
    / · se traen del 26 nov al 3 mar$/,
  );
  assert.match(
    text(agendaNote({ E, calendar: answer([cal(P, 'Personal', { skipped: 1 })]), ...window })),
    / · 1 evento no se pudo leer$/,
  );
  assert.match(
    text(
      agendaNote({
        E,
        calendar: answer([cal(P, 'Personal', { skipped: 3, truncated: true })]),
        ...window,
      }),
    ),
    / · 3 eventos no se pudieron leer · hay más eventos de los que se muestran$/,
  );
  // A problem: the events are "de las" their time, and the tag follows, with help when the address was refused.
  const rejected = agendaNote({
    E,
    calendar: answer([cal(P, 'Personal', { lastAttempt: { at, result: 'address_rejected' } })]),
    ...window,
  });
  assert.equal(
    text(rejected),
    'Google Calendar: Personal · eventos de las 11:00 a.m.Google rechazó la dirección Vuelve a conectarlo con «Conectar calendario».',
  );
  assert.deepEqual(
    find(rejected, (n) => n.attrs?.class === 'rates-tag').map((n) => n.attrs['data-tag']),
    ['failed'],
  );
  // Read yesterday: the line says so. Old: the tag says since when, and the line does not repeat it.
  assert.equal(
    text(
      agendaNote({
        E,
        calendar: answer([cal(P, 'Personal', { fetchedAt: '2026-12-03T05:21:00Z' })]),
        ...window,
      }),
    ),
    'Google Calendar: Personal · actualizado ayer, 10:21 p.m.',
  );
  assert.equal(
    text(
      agendaNote({
        E,
        calendar: answer([
          cal(P, 'Personal', {
            fetchedAt: '2026-12-03T05:21:00Z',
            lastAttempt: { at, result: 'offline' },
          }),
        ]),
        ...window,
      }),
    ),
    'Google Calendar: Personal · eventos de ayer, 10:21 p.m.No se pudo actualizar',
  );
  assert.equal(
    text(
      agendaNote({
        E,
        calendar: answer([
          cal(P, 'Personal', {
            fetchedAt: '2026-11-30T06:21:00Z',
            lastAttempt: { at, result: 'offline' },
          }),
        ]),
        ...window,
      }),
    ),
    'Google Calendar: PersonalSin actualizar desde el 29 nov',
  );
  const invalid = agendaNote({ E, calendar: answer([], [], 'invalid'), ...window });
  assert.equal(text(invalid), 'No se pudo leer tu calendario');
});

test('an Agenda event is not a link and names its calendar only when there are several', () => {
  const one = agendaEvent({
    E,
    event: ev('Dentista', '2026-12-03T16:30', '2026-12-03T17:15'),
    calendar: answer(),
  });
  assert.equal(one.tag, 'li');
  assert.equal(find(one, (n) => n.tag === 'a' || n.tag === 'button').length, 0);
  assert.deepEqual(one.children[0].children.map(text), ['4:30–5:15\u00a0p.m.', 'Dentista']);
  assert.equal(one.children.length, 1);
  const two = agendaEvent({
    E,
    event: ev('Comida', '2026-12-09T14:00', '2026-12-09T16:00', false, F),
    calendar: answer([cal(P, 'Personal'), cal(F, 'Familia')]),
  });
  assert.deepEqual([...two.children[0].children, two.children[1]].map(text), [
    '2:00–4:00\u00a0p.m.',
    'Comida',
    'Familia',
  ]);
});

test('Inicio shows today in one line: start times, at most five, nothing when there is nothing to say', () => {
  const day = '2026-12-03',
    events = [
      ev('Cumpleaños', day, '2026-12-04', true),
      ev('Llamada', day + 'T10:00', day + 'T10:45'),
      ev('Mañana', '2026-12-04T09:00', '2026-12-04T10:00'),
    ];
  assert.equal(
    todayBlock({ E, calendar: answer([], [], 'not_connected'), today: day, link, now }),
    null,
  );
  assert.equal(
    todayBlock({
      E,
      calendar: answer(undefined, [ev('Mañana', '2026-12-04T09:00', '2026-12-04T10:00')]),
      today: day,
      link,
      now,
    }),
    null,
  );
  const block = todayBlock({ E, calendar: answer(undefined, events), today: day, link, now });
  assert.equal(block.tag, 'section');
  assert.equal(find(block, (n) => n.tag === 'h2').map(text)[0], 'En tu calendario hoy');
  // Only the start: the line stays short. The end is in Agenda.
  assert.deepEqual(find(block, (n) => n.tag === 'li').map(text), [
    'Todo el díaCumpleaños',
    '10:00\u00a0a.m.Llamada',
  ]);
  assert.deepEqual(
    block.children.map((n) => n.tag),
    ['h2', 'ul', 'a'],
  );
  assert.deepEqual(
    find(block, (n) => n.tag === 'a').map((n) => [text(n), n.attrs.href]),
    [['Ver en Agenda', '#/agenda?date=2026-12-03&view=day']],
  );
  const many = Array.from({ length: 7 }, (_, i) =>
    ev('E' + i, day + 'T1' + i + ':00', day + 'T1' + i + ':30'),
  );
  const full = todayBlock({ E, calendar: answer(undefined, many), today: day, link, now });
  assert.equal(find(full, (n) => n.tag === 'li').length, 5);
  assert.equal(text(find(full, (n) => n.tag === 'a')[0]), 'Ver los 7 en Agenda');
  // No events today but a problem: say both, so an empty day is not mistaken for a free one.
  const stale = todayBlock({
    E,
    calendar: answer([cal(P, 'Personal', { lastAttempt: { at, result: 'offline' } })]),
    today: day,
    link,
    now,
  });
  assert.match(
    text(stale),
    /^En tu calendario hoyNo hay eventos hoy, según lo último que se leyó\.Ver en AgendaNo se pudo actualizar$/,
  );
  // Nothing read at all: no empty-day sentence, only what happened.
  assert.doesNotMatch(
    text(todayBlock({ E, calendar: answer([fresh(P)]), today: day, link, now })),
    /eventos hoy/,
  );
  assert.equal(connected(answer([], [], 'invalid')), true);
  assert.match(
    text(todayBlock({ E, calendar: answer([], [], 'invalid'), today: day, link, now })),
    /No se pudo leer tu calendario$/,
  );
});

test('Información says in one line whether a calendar is connected', () => {
  assert.equal(calendarInfo(null), 'No se pudo comprobar.');
  assert.equal(calendarInfo(answer([], [], 'not_connected')), 'Sin conectar.');
  assert.equal(calendarInfo(answer([], [], 'invalid')), 'No se pudo leer tu calendario.');
  assert.equal(calendarInfo(answer([cal(P, 'Personal')], [], 'examples')), 'Eventos de ejemplo.');
  assert.equal(
    calendarInfo(answer([cal(P, 'Personal'), cal(F, 'Familia')])),
    'Conectado: Personal y Familia.',
  );
  assert.equal(calendarInfo(answer([fresh(P)])), 'Conectado; aún sin consultar.');
});
