// Section charts: the Inicio's real figures, where each section helps decide.
// Every chart reads only what the section (or the same local source) already exposes,
// names its source, keeps a table twin, and shows "falló" apart from "sin datos".
import {
  readWorkspaceInsights,
  readFinanceInsights,
  areasBlock,
  carteraBlock,
  careerBlock,
} from './insights.mjs';
import { block, dayColumns, tableView } from './charts.mjs';
import { weekColumns } from './week-charts.mjs';

function node(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs))
    if (value !== null && value !== undefined && value !== false)
      el.setAttribute(name, String(value));
  el.append(
    ...children.filter((child) => child !== null && child !== undefined && child !== false),
  );
  return el;
}

// The section already says where it is: the block keeps its title and loses its own link.
function withoutLink(section) {
  section.querySelector('.dash-block-head > a, .ui-head-tools > a')?.remove();
  return section;
}

function slot(anchor, name) {
  const el = node('div', { class: 'ds-viz ds-section-chart', 'data-chart': name });
  anchor.after(el);
  return el;
}

// Weekly completions on their own, next to the open load by area.
function weeklyBlock(value, at) {
  const counts = value.completedByWeek.map((w) => w.count),
    now = counts[7],
    before = counts[6];
  const title = 'Terminados por semana',
    base = { id: 'ds-weekly-title', title, source: 'Organizar · este equipo', at, pageAt: at };
  const summary = node(
    'p',
    { class: 'dash-summary' },
    node('strong', {}, String(now)),
    ' esta semana · ' + before + ' la semana pasada',
  );
  const labels = value.completedByWeek;
  return block({
    ...base,
    state: 'ready',
    body: [
      summary,
      node(
        'div',
        { class: 'ds-weekly-frame' },
        weekColumns(counts, { label: 'Terminados por semana, últimas 8: ' + counts.join(', ') }),
      ),
      tableView(
        'Pendientes terminados por semana',
        ['Semana del', 'Terminados'],
        labels.map((w) => [w.weekStart.slice(8) + '/' + w.weekStart.slice(5, 7), w.count]),
      ),
    ],
  });
}

export async function organizarChart(anchor, { api, day, retry }) {
  const host = slot(anchor, 'organizar');
  const paint = (result) => {
    const at = new Date();
    const areas = withoutLink(areasBlock({ result, at, pageAt: at, onRetry: () => void load() }));
    const side =
      result.status === 'ok'
        ? weeklyBlock(result.value, at)
        : block({
            id: 'ds-weekly-title',
            title: 'Terminados por semana',
            source: 'Organizar · este equipo',
            at,
            pageAt: at,
            state: 'failed',
            message: 'Tus pendientes no cambiaron.',
            onRetry: () => void load(),
          });
    host.replaceChildren(areas, side);
  };
  async function load() {
    let result;
    try {
      result = { status: 'ok', value: await readWorkspaceInsights(api, day) };
    } catch {
      result = { status: 'failed' };
    }
    if (host.isConnected) paint(result);
  }
  await load();
}

// Agenda: planned and due per visible day, counted from the records on screen.
export function agendaLoad(days, today) {
  const peak = Math.max(0, ...days.map((d) => Math.max(d.planned, d.due)));
  if (!peak) return null;
  const at = new Date();
  const label = (d) =>
    new Intl.DateTimeFormat('es-MX', { weekday: 'short', timeZone: 'UTC' })
      .format(new Date(d + 'T12:00:00Z'))
      .replace('.', '');
  const grid = node(
    'ul',
    { class: 'ds-load-strip', 'aria-label': 'Carga por día' },
    ...days.map((d) => {
      const text = label(d.date) + ' ' + Number(d.date.slice(-2));
      return node(
        'li',
        {
          class: 'ds-load-day',
          'data-today': String(d.date === today),
          'aria-label': text + ': ' + d.planned + ' planeados, ' + d.due + ' vencen',
        },
        node(
          'span',
          { class: 'ds-load-label', 'aria-hidden': 'true' },
          d.date === today ? 'Hoy' : label(d.date),
        ),
        node(
          'span',
          { class: 'ds-load-number', 'aria-hidden': 'true' },
          String(Number(d.date.slice(-2))),
        ),
        dayColumns(d.planned, d.due, peak),
      );
    }),
  );
  const keys = node(
    'ul',
    { class: 'dash-legend' },
    node('li', {}, node('i', { class: 'dash-key', 'data-series': 'planned' }), 'Planeado'),
    node('li', {}, node('i', { class: 'dash-key', 'data-series': 'due' }), 'Vence'),
  );
  const section = block({
    id: 'ds-agenda-load',
    title: 'Carga de la semana',
    source: 'Agenda · registros visibles',
    at,
    pageAt: at,
    state: 'ready',
    body: [
      keys,
      grid,
      tableView(
        'Carga por día',
        ['Día', 'Planeados', 'Vencen'],
        days.map((d) => [label(d.date) + ' ' + Number(d.date.slice(-2)), d.planned, d.due]),
      ),
    ],
  });
  const host = node('div', { class: 'ds-viz ds-section-chart', 'data-chart': 'agenda' }, section);
  return host;
}

export async function carteraChart(anchor, { api, day, retry, rates = null }) {
  const host = slot(anchor, 'cartera');
  async function load() {
    let result;
    try {
      result = { status: 'ok', value: await readFinanceInsights(api, day) };
    } catch {
      result = { status: 'failed' };
    }
    if (!host.isConnected) return;
    const at = new Date();
    // The Cartera page shows the price above this block, so the block keeps only its line.
    host.replaceChildren(
      withoutLink(
        carteraBlock({
          result,
          at,
          pageAt: at,
          day,
          rates,
          brief: true,
          onRetry: () => void load(),
        }),
      ),
    );
  }
  await load();
}

export function careerChart(value, realm) {
  const at = new Date();
  return node(
    'div',
    { class: 'ds-viz ds-section-chart', 'data-chart': 'career' },
    withoutLink(
      careerBlock({ result: { status: 'ok', value }, at, pageAt: at, realm, onRetry: () => {} }),
    ),
  );
}
