// Chart primitives. Same rules as charts.mjs: own SVG and DOM, no dependencies, no network,
// no innerHTML. Text wears text tokens; marks carry the series color. Every value a
// tooltip shows is also in an accessible name or in a table twin (tooltips never gate).
// Colors come from tokens.css through classes, never from literals here.
import { attachTooltip } from './charts.mjs';

const SVG = 'http://www.w3.org/2000/svg';

function svg(tag, attrs = {}) {
  const node = document.createElementNS(SVG, tag);
  for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, String(value));
  return node;
}

function html(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs))
    if (value !== null && value !== undefined && value !== false)
      node.setAttribute(name, String(value));
  node.append(
    ...children.filter((child) => child !== null && child !== undefined && child !== false),
  );
  return node;
}

// A column with a rounded data end; square where it meets the baseline or the segment below.
function columnPath(x, width, top, bottom, rounded = true) {
  const height = bottom - top;
  if (height <= 0) return '';
  const r = rounded ? Math.min(3, width / 2, height) : 0;
  return `M${x},${bottom}V${top + r}Q${x},${top} ${x + r},${top}H${x + width - r}Q${x + width},${top} ${x + width},${top + r}V${bottom}Z`;
}

// One stacked column: the solid part is what is done, the light part what is still open.
// A 2px surface gap separates the two parts, so they never read as one block.
function stackedColumn(root, { x, width, base, scale, done, total, series }) {
  if (!total) return;
  const full = Math.max(3, Math.round(total * scale)),
    solid = done ? Math.max(2, Math.round(done * scale)) : 0;
  const top = base - full;
  if (solid >= full) {
    root.append(
      svg('path', { class: 'ds-mark ds-mark-' + series, d: columnPath(x, width, top, base) }),
    );
    return;
  }
  const split = base - solid;
  root.append(
    svg('path', {
      class: 'ds-mark ds-mark-' + series + '-open',
      d: columnPath(x, width, top, solid ? split - 2 : base),
    }),
  );
  if (solid)
    root.append(
      svg('path', {
        class: 'ds-mark ds-mark-' + series,
        d: columnPath(x, width, split, base, false),
      }),
    );
}

// The week chart inside a day tab: planned and due for one day, on a shared week scale.
export function dayStack(day, max) {
  const width = 46,
    height = 86,
    bar = 14,
    gap = 3,
    base = height - 1;
  const left = (width - (bar * 2 + gap)) / 2,
    scale = max > 0 ? (height - 6) / max : 0;
  const root = svg('svg', {
    class: 'ds-day-stack',
    viewBox: `0 0 ${width} ${height}`,
    width,
    height,
    'aria-hidden': 'true',
    focusable: 'false',
  });
  root.append(
    svg('line', { class: 'ds-baseline', x1: 1, x2: width - 1, y1: base + 0.5, y2: base + 0.5 }),
  );
  stackedColumn(root, {
    x: left,
    width: bar,
    base,
    scale,
    done: day.plannedCompleted,
    total: day.planned,
    series: 'planned',
  });
  stackedColumn(root, {
    x: left + bar + gap,
    width: bar,
    base,
    scale,
    done: day.due - day.dueOpen,
    total: day.due,
    series: 'due',
  });
  return root;
}

// Weekly counts as small columns: the current week in the accent, the rest quiet.
export function weekColumns(values, { label }) {
  const width = 112,
    height = 36,
    gap = 4,
    count = values.length;
  const bar = (width - gap * (count - 1)) / count,
    max = Math.max(1, ...values),
    base = height - 1;
  const root = svg('svg', {
    class: 'ds-week-columns',
    viewBox: `0 0 ${width} ${height}`,
    width,
    height,
    role: 'img',
    'aria-label': label,
  });
  values.forEach((value, i) => {
    const h = value ? Math.max(3, Math.round((value / max) * (height - 4))) : 0;
    const x = i * (bar + gap);
    if (h)
      root.append(
        svg('path', {
          class: i === count - 1 ? 'ds-mark ds-mark-current' : 'ds-mark ds-mark-history',
          d: columnPath(x, bar, base - h, base),
        }),
      );
    else root.append(svg('rect', { class: 'ds-mark-zero', x, y: base - 1, width: bar, height: 1 }));
  });
  return root;
}

const weekdayInitial = ['L', 'M', 'M', 'J', 'V', 'S', 'D'];
const monthShort = new Intl.DateTimeFormat('es-MX', { month: 'short', timeZone: 'UTC' });
const dayLong = new Intl.DateTimeFormat('es-MX', {
  weekday: 'short',
  day: 'numeric',
  month: 'short',
  timeZone: 'UTC',
});

// Completions by day over whole weeks, Monday first, columns are weeks. Sequential single
// hue (the accent): empty, then four steps; days after today are not drawn as zero.
export function dayGrid(days, today, { label }) {
  const weeks = Math.ceil(days.length / 7),
    cell = 15,
    gap = 4,
    left = 16,
    top = 16;
  const width = left + weeks * (cell + gap) - gap,
    height = top + 7 * (cell + gap) - gap;
  const max = Math.max(0, ...days.filter((d) => d.date <= today).map((d) => d.count));
  const level = (n) =>
    n === 0 ? 0 : max <= 4 ? Math.min(4, n) : Math.min(4, 1 + Math.floor(((n - 1) / max) * 4));
  const root = svg('svg', {
    class: 'ds-day-grid',
    viewBox: `0 0 ${width} ${height}`,
    role: 'img',
    'aria-label': label,
  });
  weekdayInitial.forEach((text, row) => {
    if (row % 2 === 0)
      root.append(
        Object.assign(
          svg('text', { class: 'ds-axis', x: 0, y: top + row * (cell + gap) + cell - 3 }),
          { textContent: text },
        ),
      );
  });
  let lastMonth = '';
  for (let w = 0; w < weeks; w++) {
    const first = days[w * 7];
    const month = monthShort.format(new Date(first.date + 'T12:00:00Z')).replace('.', '');
    if (month !== lastMonth) {
      root.append(
        Object.assign(svg('text', { class: 'ds-axis', x: left + w * (cell + gap), y: 10 }), {
          textContent: month,
        }),
      );
      lastMonth = month;
    }
    for (let d = 0; d < 7; d++) {
      const day = days[w * 7 + d];
      if (!day) continue;
      const x = left + w * (cell + gap),
        y = top + d * (cell + gap);
      if (day.date > today) {
        root.append(
          svg('rect', {
            class: 'ds-cell-future',
            x: x + 0.5,
            y: y + 0.5,
            width: cell - 1,
            height: cell - 1,
            rx: 3,
          }),
        );
        continue;
      }
      const rect = svg('rect', {
        class: 'ds-cell',
        'data-level': level(day.count),
        'data-today': String(day.date === today),
        x,
        y,
        width: cell,
        height: cell,
        rx: 3,
      });
      const title = svg('title');
      title.textContent =
        day.count +
        (day.count === 1 ? ' terminado' : ' terminados') +
        ' · ' +
        dayLong.format(new Date(day.date + 'T12:00:00Z'));
      rect.append(title);
      root.append(rect);
    }
  }
  return root;
}

// Facts that summarize the grid in words, so the message never depends on reading cells.
export function gridFacts(days, today) {
  const past = days.filter((d) => d.date <= today);
  const total = past.reduce((sum, d) => sum + d.count, 0),
    active = past.filter((d) => d.count > 0).length;
  let streak = 0;
  for (let i = past.length - 1; i >= 0; i--) {
    if (past[i].count > 0) streak++;
    else if (i === past.length - 1) continue;
    else break;
  }
  const byWeekday = Array(7).fill(0);
  past.forEach((d, i) => {
    byWeekday[i % 7] += d.count;
  });
  const best = total ? byWeekday.indexOf(Math.max(...byWeekday)) : -1;
  return { total, active, streak, bestWeekday: best };
}

// One horizontal bar split into labelled parts of a whole. Parts: {key, value, label}.
export function partsBar(parts, { label }) {
  const total = parts.reduce((sum, p) => sum + p.value, 0);
  const bar = html('div', { class: 'ds-parts', role: 'img', 'aria-label': label });
  for (const part of parts) {
    if (!part.value) continue;
    const piece = html('span', { class: 'ds-part', 'data-part': part.key });
    piece.style.flexGrow = String(part.value);
    bar.append(piece);
  }
  if (!total) bar.dataset.empty = 'true';
  return bar;
}

export { attachTooltip };
