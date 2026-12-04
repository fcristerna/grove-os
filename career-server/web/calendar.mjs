// My Google calendar, read-only, in Agenda and Inicio. The events come from a file
// that a separate program writes; this page only reads them through its own server and
// never changes them. Times are already in the app's zone, written as wall time.
import { civilDate, dateLabel, plusDays } from './day-domain.mjs';

export const CALENDAR_SCHEMA = 'grove-calendar/v1';
const object = (v) => v !== null && typeof v === 'object' && !Array.isArray(v);
const keys = (v, list) =>
  object(v) && Object.keys(v).length === list.length && list.every((k) => Object.hasOwn(v, k));
const instant = (v) =>
  typeof v === 'string' && /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$/.test(v) && civilDate(v.slice(0, 10));
const wall = (v) =>
  typeof v === 'string' &&
  /^\d{4}-\d\d-\d\dT([01]\d|2[0-3]):[0-5]\d$/.test(v) &&
  civilDate(v.slice(0, 10));
const id = (v) => typeof v === 'string' && /^[0-9a-f]{16}$/.test(v);
const text = (v, max) => typeof v === 'string' && v.length > 0 && v.length <= max;

function validEvent(e, ids) {
  return (
    keys(e, ['title', 'start', 'end', 'allDay', 'calendar']) &&
    text(e.title, 200) &&
    typeof e.allDay === 'boolean' &&
    ids.has(e.calendar) &&
    (e.allDay
      ? civilDate(e.start) && civilDate(e.end) && e.start < e.end
      : wall(e.start) && wall(e.end) && e.start <= e.end)
  );
}

function validCalendar(c) {
  const fetched = c.fetchedAt !== null;
  return (
    keys(c, ['id', 'name', 'fetchedAt', 'from', 'to', 'skipped', 'truncated', 'lastAttempt']) &&
    id(c.id) &&
    (fetched
      ? text(c.name, 80) &&
        instant(c.fetchedAt) &&
        civilDate(c.from) &&
        civilDate(c.to) &&
        c.from <= c.to
      : c.name === null && c.from === null && c.to === null) &&
    Number.isSafeInteger(c.skipped) &&
    c.skipped >= 0 &&
    typeof c.truncated === 'boolean' &&
    (c.lastAttempt === null ||
      (keys(c.lastAttempt, ['at', 'result']) &&
        instant(c.lastAttempt.at) &&
        /^[a-z_]{2,32}$/.test(c.lastAttempt.result)))
  );
}

// The server checked the file; the page checks the answer again and believes nothing else.
export function validateCalendar(v) {
  const ok =
    keys(v, ['status', 'schema', 'state', 'calendars', 'events']) &&
    v.status === 200 &&
    v.schema === CALENDAR_SCHEMA &&
    ['not_connected', 'available', 'invalid', 'examples'].includes(v.state) &&
    Array.isArray(v.calendars) &&
    Array.isArray(v.events) &&
    v.calendars.length <= 5 &&
    v.events.length <= 7500 &&
    v.calendars.every(validCalendar) &&
    new Set(v.calendars.map((c) => c.id)).size === v.calendars.length &&
    (['available', 'examples'].includes(v.state) || (!v.calendars.length && !v.events.length));
  if (!ok) throw Error('calendar');
  const ids = new Set(v.calendars.map((c) => c.id));
  if (!v.events.every((e) => validEvent(e, ids))) throw Error('calendar');
  return v;
}

export async function readCalendar(api) {
  const response = await api('/api/calendar'),
    value = await response.json();
  if (!response.ok) throw Error('calendar');
  return validateCalendar(value);
}

export const connected = (calendar) =>
  calendar !== null && ['available', 'examples', 'invalid'].includes(calendar.state);

// The days an event appears on: every day an all-day event covers; the start day otherwise.
function days(event) {
  if (!event.allDay) return [event.start.slice(0, 10)];
  const out = [];
  for (let day = event.start; day < event.end && out.length < 62; day = plusDays(day, 1))
    out.push(day);
  return out;
}

// Events by day within from..to. All-day ones first, then by time.
export function eventsByDay(calendar, from, to) {
  const out = new Map();
  if (!calendar || !['available', 'examples'].includes(calendar.state)) return out;
  for (const event of calendar.events)
    for (const day of days(event)) {
      if (day < from || day > to) continue;
      if (!out.has(day)) out.set(day, []);
      out.get(day).push(event);
    }
  for (const list of out.values())
    list.sort(
      (a, b) =>
        (a.allDay === b.allDay ? 0 : a.allDay ? -1 : 1) ||
        a.start.localeCompare(b.start) ||
        a.title.localeCompare(b.title),
    );
  return out;
}

const clock = new Intl.DateTimeFormat('es-MX', {
  hour: 'numeric',
  minute: '2-digit',
  timeZone: 'UTC',
});
const asDate = (value) => new Date(value + ':00Z');
// "a.m." stays with its hour; a long range may break only around the dash or after the day.
const hold = (value) => value.replace(/ (?=[ap]\.\s?m\.)/g, '\u00a0');
export function timeText(event) {
  if (event.allDay) return 'Todo el día';
  if (event.start === event.end) return hold(clock.format(asDate(event.start)));
  // Ending another day reads as a range to that day's hour, with the thin spaces Intl puts around the dash.
  if (event.end.slice(0, 10) !== event.start.slice(0, 10))
    return hold(
      clock.format(asDate(event.start)) +
        '\u2009–\u2009' +
        dateLabel(event.end.slice(0, 10)) +
        ', ' +
        clock.format(asDate(event.end)),
    );
  return hold(clock.formatRange(asDate(event.start), asDate(event.end)));
}

const stampTime = (value) =>
  new Intl.DateTimeFormat('es-MX', {
    hour: 'numeric',
    minute: '2-digit',
    timeZone: 'America/Mazatlan',
  }).format(new Date(value));
const stampDay = (value) =>
  new Intl.DateTimeFormat('en-CA', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    timeZone: 'America/Mazatlan',
  }).format(new Date(value));
const HOURS = 36;
// "11:00 a.m." today, "ayer, 11:21 p.m." the day before, "30 nov, 11:21 p.m." earlier.
// After "eventos de" today's time reads "las 11:00 a.m." and an earlier day "el 30 nov, …".
function when(value, now, after) {
  const day = stampDay(value),
    today = stampDay(now),
    time = stampTime(value);
  if (day === today) return (after ? 'las ' : '') + time;
  if (day === plusDays(today, -1)) return 'ayer, ' + time;
  return (after ? 'el ' : '') + dateLabel(day) + ', ' + time;
}

// What the page can say about the calendars. One problem, one tag, in words.
export function standing(calendar, now = new Date()) {
  if (!calendar || calendar.state === 'not_connected') return { kind: 'none', problems: [] };
  if (calendar.state === 'invalid')
    return {
      kind: 'problem',
      problems: [{ tag: 'failed', text: 'No se pudo leer tu calendario' }],
      fetchedAt: null,
    };
  const problems = [];
  let oldest = null;
  for (const c of calendar.calendars) {
    const name = calendar.calendars.length > 1 ? ' (' + (c.name ?? 'calendario nuevo') + ')' : '';
    const result = c.lastAttempt?.result ?? null;
    if (c.fetchedAt === null) {
      problems.push(
        result === 'address_rejected'
          ? { tag: 'failed', text: 'Google rechazó la dirección' + name, help: true }
          : result && result !== 'ok'
            ? { tag: 'failed', text: 'No se pudo consultar' + name }
            : { tag: 'pending', text: 'Aún sin consultar' + name },
      );
      continue;
    }
    if (oldest === null || c.fetchedAt < oldest) oldest = c.fetchedAt;
    const old = now - new Date(c.fetchedAt) > HOURS * 3600000;
    // "Sin actualizar desde…" already says the updates failed; a refused address still needs its own tag.
    if (result === 'address_rejected')
      problems.push({ tag: 'failed', text: 'Google rechazó la dirección' + name, help: true });
    else if (result && result !== 'ok' && !old)
      problems.push({ tag: 'failed', text: 'No se pudo actualizar' + name });
    if (old)
      problems.push({
        tag: 'old',
        text: 'Sin actualizar desde el ' + dateLabel(stampDay(c.fetchedAt)) + name,
      });
  }
  return { kind: problems.length ? 'problem' : 'current', problems, fetchedAt: oldest };
}

function namesText(calendar) {
  const names = calendar.calendars.map((c) => c.name).filter(Boolean);
  return names.length > 1
    ? names.slice(0, -1).join(', ') + ' y ' + names.at(-1)
    : (names[0] ?? null);
}

function problemsLine(E, problems) {
  if (!problems.length) return null;
  const help = problems.some((p) => p.help);
  return E(
    'p',
    { class: 'cal-problems' },
    ...problems
      .flatMap((p, i) => [
        i ? ' ' : null,
        E('span', { class: 'rates-tag', 'data-tag': p.tag }, p.text),
      ])
      .filter(Boolean),
    help
      ? E('span', { class: 'cal-help' }, ' Vuelve a conectarlo con «Conectar calendario».')
      : null,
  );
}

// Agenda: one quiet line with the source and when it was read, then the problems, if any.
export function agendaNote({ E, calendar, from, to, now = new Date() }) {
  if (!connected(calendar)) return null;
  const s = standing(calendar, now);
  const parts = [];
  if (calendar.state === 'examples') parts.push('Eventos de ejemplo');
  else if (calendar.state === 'available') {
    const names = namesText(calendar);
    parts.push('Google Calendar' + (names ? ': ' + names : ''));
    // When the events were read. An "old" tag already says since when, so the line does not repeat it.
    if (s.fetchedAt && !s.problems.some((p) => p.tag === 'old'))
      parts.push(
        (s.problems.length ? 'eventos de ' : 'actualizado ') +
          when(s.fetchedAt, now, s.problems.length > 0),
      );
  }
  const windows = calendar.calendars.filter((c) => c.from);
  if (windows.length && windows.some((c) => from < c.from || to > c.to)) {
    const first = windows.map((c) => c.from).sort()[0],
      last = windows
        .map((c) => c.to)
        .sort()
        .at(-1);
    parts.push('se traen del ' + dateLabel(first) + ' al ' + dateLabel(last));
  }
  const skipped = calendar.calendars.reduce((n, c) => n + c.skipped, 0);
  if (skipped)
    parts.push(
      skipped === 1 ? '1 evento no se pudo leer' : skipped + ' eventos no se pudieron leer',
    );
  if (calendar.calendars.some((c) => c.truncated))
    parts.push('hay más eventos de los que se muestran');
  return E(
    'div',
    { class: 'cal-note', 'data-calendar-state': calendar.state },
    parts.length
      ? E(
          'p',
          { class: 'cal-source' },
          ...parts
            .flatMap((part, i) => [i ? ' · ' : null, E('span', { class: 'cal-seg' }, part)])
            .filter(Boolean),
        )
      : null,
    problemsLine(E, s.problems),
  );
}

// One event in an Agenda day. Not a link and not a task: nothing to mark, edit or snooze.
export function agendaEvent({ E, event, calendar }) {
  const name =
    calendar.calendars.length > 1
      ? calendar.calendars.find((c) => c.id === event.calendar)?.name
      : null;
  // Time and title share the records' title column, so the calendar's name lines up with their status.
  return E(
    'li',
    { class: 'cal-event', 'data-calendar-event': '', 'data-all-day': String(event.allDay) },
    E(
      'span',
      { class: 'cal-event-main' },
      E('span', { class: 'cal-event-time' }, timeText(event)),
      E('span', { class: 'cal-event-title' }, event.title),
    ),
    name ? E('span', { class: 'cal-event-calendar' }, name) : null,
  );
}

// Información: one line on whether a calendar is connected. Names only, never an address.
export function calendarInfo(calendar) {
  if (!calendar) return 'No se pudo comprobar.';
  if (calendar.state === 'not_connected') return 'Sin conectar.';
  if (calendar.state === 'invalid') return 'No se pudo leer tu calendario.';
  if (calendar.state === 'examples') return 'Eventos de ejemplo.';
  const names = namesText(calendar);
  return names ? 'Conectado: ' + names + '.' : 'Conectado; aún sin consultar.';
}

// When an event of today starts, for the one line in Inicio: "10:00 a.m." or "Todo el día".
export function startText(event) {
  return event.allDay ? 'Todo el día' : hold(clock.format(asDate(event.start)));
}

// Inicio: one line under the numbers with today's events, where it is seen on opening.
// Nothing when no calendar is connected, or when today is free and nothing failed.
export function todayBlock({ E, calendar, today, link, now = new Date() }) {
  if (!connected(calendar)) return null;
  const list = eventsByDay(calendar, today, today).get(today) ?? [];
  const s = standing(calendar, now);
  if (!list.length && s.kind !== 'problem') return null;
  const shown = list.slice(0, 5),
    more = list.length - shown.length;
  const href = '#/agenda?date=' + today + '&view=day';
  return E(
    'section',
    { class: 'cal-today cal-strip', 'aria-labelledby': 'cal-today-title' },
    E('h2', { id: 'cal-today-title' }, 'En tu calendario hoy'),
    shown.length
      ? E(
          'ul',
          {},
          ...shown.map((event) =>
            E(
              'li',
              { 'data-calendar-event': '' },
              E('span', { class: 'cal-event-time' }, startText(event)),
              E('span', { class: 'cal-event-title' }, event.title),
            ),
          ),
        )
      : null,
    // An empty day is said only when some events were read; otherwise the tag alone tells what happened.
    shown.length || !s.fetchedAt
      ? null
      : E('p', { class: 'cal-empty' }, 'No hay eventos hoy, según lo último que se leyó.'),
    // «Ver el día» is taken by Continuar, which opens the tasks; this one opens Agenda.
    link(
      more > 0 ? 'Ver los ' + list.length + ' en Agenda' : 'Ver en Agenda',
      href,
      'workspace-text-link',
    ),
    problemsLine(E, s.problems),
  );
}
