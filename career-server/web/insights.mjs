// Visual home: validated aggregate reads and the blocks that render them.
// Each block answers one question, names its source and its update time, and
// keeps "no data" (the source answered, nothing to show) apart from "failed".
import {
  WORKSPACE_SCHEMA,
  UUID,
  civilDate,
  workspaceRead,
  recordHref,
  dateLabel,
  plusDays,
  weekStart,
} from './workspace-domain.mjs';
import { financeRead, financeHref, money, currencies } from './day-domain.mjs';
import { block, meter, orderedBars, sparkline, tableView } from './charts.mjs';
import { weekColumns, dayGrid, gridFacts, partsBar } from './week-charts.mjs';
import { monthEstimate } from './exchange-rates.mjs';

const count = (v) => Number.isSafeInteger(v) && v >= 0;
const object = (v) => v && typeof v === 'object' && !Array.isArray(v);
const areaLabels = Object.freeze({ personal: 'Personal', studies: 'Estudios', studio: 'Studio' });
// Pipeline order of the career application statuses; closed stages are context, not the story.
const stages = [
  ['sent', 'Enviada'],
  ['ack', 'Recibida'],
  ['oa', 'Evaluación'],
  ['interview', 'Entrevista'],
  ['offer', 'Oferta'],
];
const closedStages = [
  ['rejected', 'Rechazada'],
  ['ghosted', 'Sin respuesta'],
  ['withdrawn', 'Retirada'],
];

export function validateWorkspaceInsights(v, day) {
  const ok =
    object(v) &&
    v.schema === WORKSPACE_SCHEMA &&
    v.source === 'local-personal' &&
    v.view === 'insights' &&
    v.today === day &&
    Number.isSafeInteger(v.revision) &&
    object(v.week) &&
    v.week.start === weekStart(day) &&
    Array.isArray(v.week.days) &&
    v.week.days.length === 7 &&
    v.week.days.every(
      (d, i) =>
        object(d) &&
        d.date === plusDays(v.week.start, i) &&
        ['planned', 'plannedCompleted', 'due', 'dueOpen'].every((k) => count(d[k])) &&
        d.plannedCompleted <= d.planned &&
        d.dueOpen <= d.due,
    ) &&
    object(v.tasks) &&
    ['open', 'overdue', 'today', 'unplanned'].every((k) => count(v.tasks[k])) &&
    Array.isArray(v.completedByWeek) &&
    v.completedByWeek.length === 8 &&
    v.completedByWeek.every((w) => object(w) && civilDate(w.weekStart) && count(w.count)) &&
    v.completedByWeek[7].weekStart === v.week.start &&
    Array.isArray(v.completedByDay) &&
    v.completedByDay.length === 84 &&
    v.completedByDay.every(
      (d, i) => object(d) && d.date === plusDays(plusDays(v.week.start, -77), i) && count(d.count),
    ) &&
    object(v.openByArea) &&
    Object.keys(v.openByArea).length === 3 &&
    Object.keys(areaLabels).every((k) => count(v.openByArea[k])) &&
    object(v.projects) &&
    count(v.projects.total) &&
    Array.isArray(v.projects.items) &&
    v.projects.items.length <= 6 &&
    v.projects.items.length <= v.projects.total &&
    v.projects.items.every(
      (p) =>
        object(p) &&
        UUID.test(p.id) &&
        typeof p.title === 'string' &&
        p.title.trim() &&
        p.title.length <= 200 &&
        Object.hasOwn(areaLabels, p.area) &&
        count(p.tasks) &&
        count(p.completed) &&
        count(p.overdue) &&
        p.completed <= p.tasks &&
        p.overdue <= p.tasks,
    );
  if (!ok) throw Error('workspace_insights');
  return v;
}

export function validateFinanceInsights(v, day) {
  const minor = (x) => count(x);
  const ok =
    object(v) &&
    v.schema === 'grove-local-finance/v1' &&
    v.source === 'local-finance' &&
    v.view === 'insights' &&
    v.today === day &&
    v.month === day.slice(0, 7) &&
    Number.isSafeInteger(v.revision) &&
    Array.isArray(v.currencies) &&
    v.currencies.length <= 3 &&
    v.currencies.every(
      (c) =>
        object(c) &&
        Object.hasOwn(currencies, c.currency) &&
        object(c.dueInMonth) &&
        ['count', 'amountMinor', 'paidMinor', 'remainingMinor'].every((k) =>
          minor(c.dueInMonth[k]),
        ) &&
        c.dueInMonth.paidMinor + c.dueInMonth.remainingMinor === c.dueInMonth.amountMinor &&
        minor(c.paidInMonthMinor) &&
        minor(c.overdueMinor) &&
        count(c.overdueCount),
    ) &&
    new Set(v.currencies.map((c) => c.currency)).size === v.currencies.length &&
    (v.nextPayable === null ||
      (object(v.nextPayable) &&
        UUID.test(v.nextPayable.id) &&
        typeof v.nextPayable.title === 'string' &&
        v.nextPayable.direction === 'payable' &&
        Object.hasOwn(currencies, v.nextPayable.currency) &&
        minor(v.nextPayable.remainingMinor) &&
        v.nextPayable.remainingMinor > 0 &&
        civilDate(v.nextPayable.dueDate) &&
        v.nextPayable.dueDate >= day));
  if (!ok) throw Error('finance_insights');
  return v;
}

export async function readWorkspaceInsights(api, day) {
  return validateWorkspaceInsights(
    await workspaceRead(api, 'read', { view: 'insights', today: day }),
    day,
  );
}

export async function readFinanceInsights(api, day) {
  return validateFinanceInsights(
    await financeRead(api, 'read', { view: 'insights', today: day }),
    day,
  );
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs))
    if (value !== null && value !== undefined && value !== false)
      node.setAttribute(name, String(value));
  node.append(
    ...children.filter((child) => child !== null && child !== undefined && child !== false),
  );
  return node;
}

const plural = (n, one, many) => n + ' ' + (n === 1 ? one : many);
const percent = (part, whole) => (whole > 0 ? Math.round((part / whole) * 100) + ' %' : '0 %');
const monthName = (day) =>
  new Intl.DateTimeFormat('es-MX', { month: 'long', timeZone: 'UTC' }).format(
    new Date(day + 'T12:00:00Z'),
  );

function daysUntil(from, to) {
  return Math.round((Date.parse(to + 'T12:00:00Z') - Date.parse(from + 'T12:00:00Z')) / 86400000);
}

// The name of the number is enough; only the weekly change keeps a note.
// Trend and delta let the weekly change show its sign and arrow, never color alone.
function stat({
  label,
  value,
  note = null,
  href,
  flag = false,
  extra = null,
  aria,
  trend = null,
  delta = null,
}) {
  return el(
    'a',
    {
      class: 'dash-stat',
      href,
      'aria-label': aria,
      'data-flag': flag ? 'true' : 'false',
      'data-zero': value === 0 ? 'true' : 'false',
      'data-trend': trend,
      'data-delta': delta,
    },
    el('span', { class: 'dash-stat-label' }, label),
    el('span', { class: 'dash-stat-value' }, String(value)),
    note ? el('span', { class: 'dash-stat-note' }, note) : null,
    extra,
  );
}

// Four headline counts that each lead to a decision: triage, today, planning, pace.
export function pulseBlock({ result, at, pageAt = null, day, onRetry }) {
  if (result.status !== 'ok')
    return block({
      id: 'dash-pulse-title',
      kind: 'pulse',
      title: 'Tu semana en números',
      source: 'Organizar · este equipo',
      state: 'failed',
      at,
      pageAt,
      message: 'Los indicadores no se pudieron calcular. Tus pendientes no cambiaron.',
      onRetry,
    });
  const v = result.value,
    weeks = v.completedByWeek.map((w) => w.count),
    current = weeks[7],
    previous = weeks[6];
  const delta = current - previous;
  const deltaText =
    delta === 0
      ? 'Igual que la semana pasada'
      : plural(Math.abs(delta), delta > 0 ? 'más' : 'menos', delta > 0 ? 'más' : 'menos') +
        ' que la semana pasada';
  // The eight weeks as columns (real counts), the current one in the accent.
  const trend = weekColumns(weeks, {
    label: 'Terminados por semana, últimas 8: ' + weeks.join(', '),
  });
  const tiles = el(
    'div',
    { class: 'dash-pulse-grid' },
    stat({
      label: 'Vencidos',
      value: v.tasks.overdue,
      href: '#/attention',
      flag: v.tasks.overdue > 0,
      aria:
        plural(v.tasks.overdue, 'pendiente vencido', 'pendientes vencidos') +
        ' con fecha pasada. Abrir Atención.',
    }),
    stat({
      label: 'Para hoy',
      value: v.tasks.today,
      href: '#/tasks?day=' + day,
      aria:
        plural(v.tasks.today, 'pendiente', 'pendientes') +
        ' planeados o que vencen hoy. Abrir el día.',
    }),
    stat({
      label: 'Sin planear',
      value: v.tasks.unplanned,
      href: '#/plan?week=' + v.week.start,
      aria:
        plural(v.tasks.unplanned, 'pendiente abierto', 'pendientes abiertos') +
        ' sin día asignado. Planear la semana.',
    }),
    stat({
      label: 'Terminados',
      value: current,
      note: deltaText,
      href: '#/tasks?filter=completed',
      extra: trend,
      trend: delta > 0 ? 'up' : delta < 0 ? 'down' : 'flat',
      delta: String(Math.abs(delta)),
      aria:
        plural(current, 'pendiente terminado', 'pendientes terminados') +
        ' esta semana. ' +
        deltaText +
        '.',
    }),
  );
  return block({
    id: 'dash-pulse-title',
    kind: 'pulse',
    title: 'Tu semana en números',
    source: 'Organizar · este equipo',
    state: 'ready',
    at,
    pageAt,
    body: [
      tiles,
      tableView(
        'Pendientes terminados por semana',
        ['Semana del', 'Terminados'],
        v.completedByWeek.map((w) => [dateLabel(w.weekStart), w.count]),
      ),
    ],
  });
}

// Active projects: how far each one is, and where something is already late.
export function projectsBlock({ result, at, pageAt = null, onRetry }) {
  const base = {
    id: 'dash-projects-title',
    title: 'Avance de proyectos',
    href: '#/projects',
    linkText: 'Ver todos',
    source: 'Organizar · este equipo',
    at,
    pageAt,
  };
  if (result.status !== 'ok')
    return block({
      ...base,
      state: 'failed',
      onRetry,
      message: 'El avance no se pudo calcular. Abre Proyectos para revisarlos.',
    });
  const { items, total } = result.value.projects;
  if (!items.length)
    return block({
      ...base,
      state: 'empty',
      message: 'No hay proyectos activos. Los que crees aparecerán aquí con su avance.',
    });
  const list = el(
    'ul',
    { class: 'dash-meter-list' },
    ...items.map((p) =>
      el(
        'li',
        { 'data-workspace-record': p.id },
        el(
          'div',
          { class: 'dash-meter-name' },
          el('a', { href: recordHref('project', p.id) }, p.title),
          el('span', { class: 'workspace-meta' }, areaLabels[p.area]),
        ),
        p.tasks
          ? partsBar(
              [
                { key: 'done', value: p.completed },
                { key: 'late', value: p.overdue },
                { key: 'open', value: p.tasks - p.completed - p.overdue },
              ],
              {
                label:
                  p.title +
                  ': ' +
                  p.completed +
                  ' de ' +
                  p.tasks +
                  ' terminados' +
                  (p.overdue ? ', ' + plural(p.overdue, 'vencido', 'vencidos') : ''),
              },
            )
          : el('span', { class: 'dash-meter-none' }, 'Sin pendientes ligados'),
        el(
          'div',
          { class: 'dash-meter-figure' },
          p.tasks ? el('strong', {}, p.completed + ' de ' + p.tasks) : null,
          p.overdue
            ? el('span', { class: 'dash-flag' }, plural(p.overdue, 'vencido', 'vencidos'))
            : null,
        ),
      ),
    ),
  );
  const body = [
    partsLegend([
      ['done', 'Terminados'],
      ['late', 'Vencidos'],
      ['open', 'Pendientes'],
    ]),
    list,
  ];
  if (total > items.length)
    body.push(
      el(
        'p',
        { class: 'workspace-page-count' },
        'Mostrando ' + items.length + ' de ' + total + ' proyectos activos.',
      ),
    );
  body.push(
    tableView(
      'Avance de proyectos activos',
      ['Proyecto', 'Terminados', 'Total', 'Vencidos'],
      items.map((p) => [p.title, p.completed, p.tasks, p.overdue]),
    ),
  );
  return block({ ...base, state: 'ready', body });
}

// Cartera: the next payment due, and how much of this month's outflows is paid.
// Inicio passes rates (null when they could not be read) and what is still missing this
// month is also estimated in pesos. The Cartera page passes none: it shows its own estimate.
export function carteraBlock({ result, at, pageAt = null, day, rates, onRetry }) {
  const base = {
    id: 'dash-cartera-title',
    title: 'Cartera del mes',
    href: '#/cartera',
    linkText: 'Ver Cartera',
    source: 'Cartera · este equipo',
    at,
    pageAt,
  };
  if (result.status !== 'ok')
    return block({
      ...base,
      state: 'failed',
      onRetry,
      message:
        'Los pagos no se pudieron resumir. Esto no significa que no tengas pagos pendientes.',
    });
  const v = result.value,
    month = monthName(day);
  const active = v.currencies.filter(
    (c) => c.dueInMonth.amountMinor || c.overdueMinor || c.paidInMonthMinor,
  );
  if (!active.length && !v.nextPayable)
    return block({
      ...base,
      state: 'empty',
      message: 'No hay pagos registrados para ' + month + ' ni pagos próximos.',
    });
  const body = [];
  if (v.nextPayable) {
    const n = v.nextPayable,
      days = daysUntil(day, n.dueDate);
    body.push(
      el(
        'div',
        { class: 'dash-next' },
        el('span', { class: 'dash-stat-label' }, 'Próximo pago'),
        el(
          'a',
          { class: 'dash-next-amount', href: financeHref('obligation', n.id) },
          money(n.remainingMinor, n.currency),
        ),
        el(
          'span',
          { class: 'dash-next-meta' },
          n.title +
            ' · ' +
            dateLabel(n.dueDate) +
            ' · ' +
            (days === 0 ? 'vence hoy' : days === 1 ? 'mañana' : 'en ' + days + ' días'),
        ),
      ),
    );
  } else body.push(el('p', { class: 'workspace-muted' }, 'No hay pagos próximos con fecha.'));
  for (const c of active) {
    const due = c.dueInMonth,
      title = 'Salidas de ' + month + (active.length > 1 ? ' · ' + c.currency : '');
    const rows = [
      el(
        'div',
        { class: 'dash-month-head' },
        el('span', { class: 'dash-stat-label' }, title),
        el('strong', {}, money(due.amountMinor, c.currency)),
      ),
    ];
    if (due.amountMinor) {
      rows.push(
        partsBar(
          [
            { key: 'paid', value: due.paidMinor },
            { key: 'open', value: due.remainingMinor },
          ],
          {
            label:
              title +
              ': pagado ' +
              money(due.paidMinor, c.currency) +
              ' de ' +
              money(due.amountMinor, c.currency),
          },
        ),
        el(
          'ul',
          { class: 'dash-legend' },
          el(
            'li',
            {},
            el('i', { class: 'dash-key', 'data-series': 'paid' }),
            'Pagado ',
            el('strong', {}, money(due.paidMinor, c.currency)),
          ),
          el(
            'li',
            {},
            el('i', { class: 'dash-key', 'data-series': 'track' }),
            'Falta ',
            el('strong', {}, money(due.remainingMinor, c.currency)),
          ),
        ),
      );
    } else rows.push(el('p', { class: 'workspace-muted' }, 'Nada vence este mes.'));
    if (c.overdueMinor)
      rows.push(
        el(
          'p',
          { class: 'dash-warning' },
          el('span', { class: 'dash-flag' }, 'Vencido'),
          money(c.overdueMinor, c.currency) +
            ' sin pagar en ' +
            plural(c.overdueCount, 'compromiso', 'compromisos'),
        ),
      );
    body.push(el('div', { class: 'dash-month', 'data-currency': c.currency }, ...rows));
  }
  const estimated =
    rates === undefined ? null : monthEstimate({ E: el, insights: v, rates, today: day });
  if (estimated) body.push(estimated);
  body.push(
    tableView(
      'Salidas de ' + month,
      ['Moneda', 'Vence en el mes', 'Pagado', 'Falta', 'Vencido'],
      active.map((c) => [
        c.currency,
        money(c.dueInMonth.amountMinor, c.currency),
        money(c.dueInMonth.paidMinor, c.currency),
        money(c.dueInMonth.remainingMinor, c.currency),
        money(c.overdueMinor, c.currency),
      ]),
    ),
  );
  return block({ ...base, state: 'ready', body });
}

// Career: applications per stage in pipeline order, and the next follow-up.
export function careerBlock({ result, at, pageAt = null, realm, onRetry }) {
  const source = realm === 'examples' ? 'Career · ejemplos ficticios' : 'Career · solo lectura';
  const base = {
    id: 'dash-career-title',
    title: 'Postulaciones por etapa',
    href: '#/career/applications',
    linkText: 'Ver candidaturas',
    source,
    pageAt,
  };
  if (result.status !== 'ok' || result.value.status !== 'available')
    return block({
      ...base,
      at,
      state: 'failed',
      onRetry,
      message: 'La fuente de candidaturas no respondió. No equivale a cero postulaciones.',
    });
  const v = result.value,
    observed = Date.parse(v.observedAt ?? ''),
    stamp = Number.isFinite(observed) ? new Date(observed) : at;
  if (!v.applications.length)
    return block({
      ...base,
      at: stamp,
      state: 'empty',
      message: 'La fuente respondió y no tiene postulaciones registradas.',
    });
  const tally = Object.fromEntries([...stages, ...closedStages].map(([key]) => [key, 0]));
  for (const row of v.applications) tally[row.status] += 1;
  const rows = [
    ...stages.map(([key, label]) => ({ label, value: tally[key] })),
    ...closedStages
      .filter(([key]) => tally[key])
      .map(([key, label]) => ({ label, value: tally[key], muted: true })),
  ];
  const open = stages.reduce((sum, [key]) => sum + tally[key], 0);
  const body = [
    el(
      'p',
      { class: 'dash-summary' },
      el('strong', {}, String(v.applications.length)),
      ' ' +
        (v.applications.length === 1 ? 'postulación' : 'postulaciones') +
        ' · ' +
        plural(open, 'en proceso', 'en proceso'),
    ),
    orderedBars(rows, { caption: 'Postulaciones por etapa' }),
  ];
  if (v.truncated)
    body.push(
      el(
        'p',
        { class: 'dash-note' },
        'Corte de ' + v.applications.length + ' registros: puede haber más en la fuente.',
      ),
    );
  const next = v.applications
    .filter((row) => row.next_action && !['rejected', 'withdrawn'].includes(row.status))
    .sort(
      (a, b) =>
        (a.next_followup_at ?? '9999').localeCompare(b.next_followup_at ?? '9999') ||
        a.id.localeCompare(b.id),
    )[0];
  if (next)
    body.push(
      el(
        'div',
        { class: 'dash-next dash-career-next', 'data-career-application': next.id },
        el('span', { class: 'dash-stat-label' }, 'Siguiente seguimiento'),
        el('a', { href: '#/career/applications/' + next.id }, next.next_action),
        el(
          'span',
          { class: 'dash-next-meta' },
          next.opportunity.company +
            (typeof next.next_followup_at === 'string' &&
            civilDate(next.next_followup_at.slice(0, 10))
              ? ' · ' + dateLabel(next.next_followup_at.slice(0, 10))
              : ''),
        ),
      ),
    );
  body.push(
    tableView(
      'Postulaciones por etapa',
      ['Etapa', 'Postulaciones'],
      rows.map((r) => [r.label, r.value]),
    ),
  );
  return block({ ...base, at: stamp, state: 'ready', body });
}

// A key for parts bars, written once per block.
function partsLegend(entries) {
  return el(
    'ul',
    { class: 'dash-legend ds-parts-legend' },
    ...entries.map(([key, text]) =>
      el('li', {}, el('i', { class: 'ds-key', 'data-part': key }), text),
    ),
  );
}

const weekdays = ['lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado', 'domingo'];

// Consistency: completions by day over twelve weeks. The grid is the frame where each
// finished task lands on its day; the line above says the same in words.
export function rhythmBlock({ result, at, pageAt = null, day, onRetry }) {
  const base = {
    id: 'ds-rhythm-title',
    kind: 'rhythm',
    title: 'Constancia',
    href: '#/tasks?filter=completed',
    linkText: 'Ver terminados',
    source: 'Organizar · este equipo',
    at,
    pageAt,
  };
  if (result.status !== 'ok')
    return block({
      ...base,
      state: 'failed',
      onRetry,
      message: 'La constancia no se pudo calcular. Tus pendientes no cambiaron.',
    });
  const days = result.value.completedByDay,
    facts = gridFacts(days, day);
  const summary = facts.total
    ? [
        el('strong', {}, String(facts.total)),
        ' ' + (facts.total === 1 ? 'terminado' : 'terminados') + ' en 12 semanas',
        facts.streak > 1 ? ' · racha de ' + facts.streak + ' días' : '',
        facts.bestWeekday >= 0 ? ' · más los ' + weekdays[facts.bestWeekday] : '',
      ]
    : ['Sin pendientes terminados en estas 12 semanas. Cada uno aparecerá en su día.'];
  const grid = dayGrid(days, day, {
    label:
      'Pendientes terminados por día, últimas 12 semanas: ' +
      facts.total +
      ' en total, ' +
      facts.active +
      ' días con al menos uno.',
  });
  const scale = el(
    'div',
    { class: 'ds-grid-scale', 'aria-hidden': 'true' },
    el('span', {}, 'Menos'),
    ...[0, 1, 2, 3, 4].map((n) => el('i', { class: 'ds-cell-key', 'data-level': n })),
    el('span', {}, 'Más'),
  );
  const weeks = Array.from({ length: 12 }, (_, w) => days.slice(w * 7, w * 7 + 7));
  const table = tableView(
    'Pendientes terminados por día, últimas 12 semanas',
    ['Semana del', 'L', 'M', 'M', 'J', 'V', 'S', 'D', 'Total'],
    weeks.map((w) => [
      dateLabel(w[0].date),
      ...w.map((d) => (d.date > day ? '—' : d.count)),
      w.filter((d) => d.date <= day).reduce((n, d) => n + d.count, 0),
    ]),
  );
  return block({
    ...base,
    state: 'ready',
    body: [
      el('p', { class: 'dash-summary ds-rhythm-summary' }, ...summary.filter(Boolean)),
      el('div', { class: 'ds-grid-frame' }, grid),
      scale,
      table,
    ],
  });
}

// Open work by area: where the load sits today.
export function areasBlock({ result, at, pageAt = null, onRetry }) {
  const base = {
    id: 'ds-areas-title',
    kind: 'areas',
    title: 'Abiertos por área',
    href: '#/tasks',
    linkText: 'Ver pendientes',
    source: 'Organizar · este equipo',
    at,
    pageAt,
  };
  if (result.status !== 'ok')
    return block({
      ...base,
      state: 'failed',
      onRetry,
      message: 'El reparto no se pudo calcular. Abre Organizar para revisarlo.',
    });
  const v = result.value.openByArea,
    total = Object.values(v).reduce((a, b) => a + b, 0);
  if (!total)
    return block({
      ...base,
      state: 'empty',
      message: 'No hay pendientes abiertos. Lo que captures aparecerá aquí, por área.',
    });
  const rows = Object.entries(areaLabels).map(([key, label]) => ({
    label,
    value: v[key],
    href: '#/tasks?area=' + key,
  }));
  return block({
    ...base,
    state: 'ready',
    body: [
      el(
        'p',
        { class: 'dash-summary' },
        el('strong', {}, String(total)),
        ' ' + (total === 1 ? 'pendiente abierto' : 'pendientes abiertos'),
      ),
      orderedBars(rows, { caption: 'Pendientes abiertos por área' }),
      tableView(
        'Pendientes abiertos por área',
        ['Área', 'Abiertos'],
        rows.map((r) => [r.label, r.value]),
      ),
    ],
  });
}
