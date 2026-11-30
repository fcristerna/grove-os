// Chart primitives: own SVG and DOM, no dependencies, no network, no innerHTML.
// Text always comes from text tokens; marks carry the series color. Every value a
// tooltip shows is also in an accessible name or a table view (tooltips never gate).
const SVG = 'http://www.w3.org/2000/svg';
export const SERIES = Object.freeze({ planned: 'Planeado', due: 'Vence' });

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

// A column with a 4px rounded data end and a square end on the baseline.
function columnPath(x, width, top, base) {
  const height = base - top;
  if (height <= 0) return '';
  const r = Math.min(4, width / 2, height);
  return `M${x},${base}V${top + r}Q${x},${top} ${x + r},${top}H${x + width - r}Q${x + width},${top} ${x + width},${top + r}V${base}Z`;
}

// Two columns for one day (planned, due) on a shared week scale.
export function dayColumns(planned, due, max) {
  const width = 44,
    height = 66,
    bar = 13,
    gap = 2,
    base = height - 1;
  const left = (width - (bar * 2 + gap)) / 2;
  const scale = (value) => (max > 0 ? Math.round((value / max) * (height - 4)) : 0);
  const root = svg('svg', {
    class: 'dash-day-columns',
    viewBox: `0 0 ${width} ${height}`,
    width,
    height,
    'aria-hidden': 'true',
    focusable: 'false',
  });
  root.append(
    svg('line', { class: 'dash-baseline', x1: 2, x2: width - 2, y1: base + 0.5, y2: base + 0.5 }),
  );
  const planHeight = scale(planned),
    dueHeight = scale(due);
  if (planHeight)
    root.append(
      svg('path', {
        class: 'dash-mark-planned',
        d: columnPath(left, bar, base - planHeight, base),
      }),
    );
  if (dueHeight)
    root.append(
      svg('path', {
        class: 'dash-mark-due',
        d: columnPath(left + bar + gap, bar, base - dueHeight, base),
      }),
    );
  return root;
}

// Trend of weekly counts: de-emphasis line, current point in the accent with a surface ring.
export function sparkline(values, { label }) {
  const width = 104,
    height = 30,
    pad = 4;
  const max = Math.max(1, ...values);
  const step = values.length > 1 ? (width - pad * 2) / (values.length - 1) : 0;
  const point = (value, i) => [pad + i * step, height - pad - (value / max) * (height - pad * 2)];
  const root = svg('svg', {
    class: 'dash-spark',
    viewBox: `0 0 ${width} ${height}`,
    width,
    height,
    role: 'img',
    'aria-label': label,
  });
  const points = values.map(point);
  root.append(
    svg('polyline', { class: 'dash-spark-line', points: points.map((p) => p.join(',')).join(' ') }),
  );
  const [x, y] = points[points.length - 1];
  root.append(
    svg('circle', { class: 'dash-spark-ring', cx: x, cy: y, r: 6 }),
    svg('circle', { class: 'dash-spark-dot', cx: x, cy: y, r: 4 }),
  );
  return root;
}

// One ratio against its whole. The track is a light step of the fill's own ramp.
export function meter({ value, total, label, tone = 'accent' }) {
  const share = total > 0 ? Math.min(1, value / total) : 0;
  const track = html('div', {
    class: 'dash-meter',
    'data-tone': tone,
    role: 'img',
    'aria-label': label,
  });
  const fill = html('span', { class: 'dash-meter-fill' });
  fill.style.width = (share * 100).toFixed(2) + '%';
  if (share > 0 && share < 0.04) fill.style.width = '4%';
  track.append(fill);
  return track;
}

// Ordered horizontal bars on one baseline, value at the tip. Rows: {label, value, muted, href}.
export function orderedBars(rows, { caption }) {
  const max = Math.max(1, ...rows.map((row) => row.value));
  const list = html('ul', { class: 'dash-bars', 'aria-label': caption });
  for (const row of rows) {
    const bar = html('span', { class: 'dash-bar', 'data-muted': String(Boolean(row.muted)) });
    bar.style.setProperty('--dash-share', String(row.value / max));
    const name = row.href ? html('a', { href: row.href }, row.label) : html('span', {}, row.label);
    list.append(
      html(
        'li',
        { 'data-zero': String(row.value === 0) },
        html('span', { class: 'dash-bar-label' }, name),
        html('span', { class: 'dash-bar-track', 'aria-hidden': 'true' }, bar),
        html('span', { class: 'dash-bar-value' }, String(row.value)),
      ),
    );
  }
  return list;
}

// A collapsed table twin, so every value is readable without hover or color.
export function tableView(caption, headers, rows) {
  const table = html(
    'table',
    { class: 'dash-table' },
    html('caption', {}, caption),
    html('thead', {}, html('tr', {}, ...headers.map((text) => html('th', { scope: 'col' }, text)))),
    html(
      'tbody',
      {},
      ...rows.map((cells) =>
        html(
          'tr',
          {},
          ...cells.map((text, i) =>
            i === 0 ? html('th', { scope: 'row' }, text) : html('td', {}, String(text)),
          ),
        ),
      ),
    ),
  );
  return html(
    'details',
    { class: 'dash-table-view' },
    html('summary', {}, 'Ver como tabla'),
    table,
  );
}

// The table twin opens from a small "Tabla" control beside the block heading.
// Same table, same caption; the control names what it opens (label in name).
let tableSerial = 0;
export function liftTables(head, scope) {
  for (const view of [...scope.querySelectorAll(':scope > details.dash-table-view')]) {
    const table = view.querySelector('table'),
      caption = table.querySelector('caption')?.textContent ?? 'datos';
    const id = 'ui-table-' + ++tableSerial;
    const region = html('div', { id, class: 'ui-table-region', hidden: '' }, table);
    const toggle = html(
      'button',
      {
        type: 'button',
        class: 'ui-table-toggle',
        'aria-expanded': 'false',
        'aria-controls': id,
        'aria-label': 'Tabla: ' + caption,
      },
      'Tabla',
    );
    toggle.addEventListener('click', () => {
      const open = region.hidden;
      region.hidden = !open;
      toggle.setAttribute('aria-expanded', String(open));
      toggle.textContent = open ? 'Ocultar tabla' : 'Tabla';
      toggle.setAttribute('aria-label', (open ? 'Ocultar tabla: ' : 'Tabla: ') + caption);
    });
    view.replaceWith(region);
    // Toggle and link travel together when the heading wraps.
    let tools = head.querySelector(':scope > .ui-head-tools');
    if (!tools) {
      tools = html('span', { class: 'ui-head-tools' });
      const link = head.querySelector(':scope > a');
      if (link) tools.append(link);
      head.append(tools);
    }
    tools.prepend(toggle);
  }
}

// One shared tooltip per page: follows hover and keyboard focus, hidden from
// assistive tech because the same text is the target's accessible name.
let tip = null;
export function attachTooltip(target, lines) {
  const show = () => {
    if (!tip || !tip.isConnected) {
      tip = html('div', { class: 'dash-tooltip', role: 'presentation', 'aria-hidden': 'true' });
      document.body.append(tip);
    }
    tip.replaceChildren(
      ...lines().map(([value, text, key]) =>
        html(
          'div',
          { class: 'dash-tooltip-row' },
          key ? html('i', { class: 'dash-key', 'data-series': key }) : null,
          html('strong', {}, value),
          html('span', {}, text),
        ),
      ),
    );
    const box = target.getBoundingClientRect();
    tip.hidden = false;
    const width = tip.offsetWidth;
    tip.style.left =
      Math.max(8, Math.min(innerWidth - width - 8, box.left + box.width / 2 - width / 2)) + 'px';
    tip.style.top = Math.max(8, box.top - tip.offsetHeight - 8) + 'px';
  };
  const hide = () => {
    if (tip) tip.hidden = true;
  };
  target.addEventListener('pointerenter', show);
  target.addEventListener('pointerleave', hide);
  target.addEventListener('focus', show);
  target.addEventListener('blur', hide);
  return target;
}

export function hideTooltip() {
  if (tip) tip.hidden = true;
}

// Source and freshness line shared by every block.
const clock = new Intl.DateTimeFormat('es-MX', {
  hour: '2-digit',
  minute: '2-digit',
  timeZone: 'America/Mazatlan',
});
export function freshness(source, at, prefix = 'Actualizado ') {
  const time = at instanceof Date && Number.isFinite(at.getTime()) ? at : null;
  return html(
    'p',
    { class: 'dash-source' },
    html('span', {}, source),
    time
      ? html('time', { datetime: time.toISOString() }, prefix + clock.format(time))
      : html('span', {}, 'Sin hora de actualización'),
  );
}

export function updatedAt(at) {
  const time = at instanceof Date && Number.isFinite(at.getTime()) ? at : null;
  return time
    ? html('time', { datetime: time.toISOString() }, 'Actualizado ' + clock.format(time))
    : html('span', {}, 'Sin hora de actualización');
}

// A block frame. state: 'ready' | 'empty' | 'failed'. "Sin datos" and "falló" never look alike.
// With pageAt, the source line appears only on failure or when this block's time differs.
export function block({
  id,
  kind = '',
  title,
  href,
  linkText = 'Abrir',
  source,
  at,
  pageAt = null,
  state,
  message,
  onRetry,
  body = [],
}) {
  const head = html(
    'div',
    { class: 'dash-block-head' },
    html('h2', { id }, title),
    href ? html('a', { href, class: 'workspace-text-link' }, linkText) : null,
  );
  const root = html(
    'section',
    {
      class: 'dash-block' + (kind ? ' dash-block--' + kind : ''),
      'data-state': state,
      'aria-labelledby': id,
    },
    head,
  );
  if (state === 'failed') {
    const retry = html('button', { type: 'button', class: 'secondary dash-retry' }, 'Reintentar');
    if (onRetry) retry.addEventListener('click', onRetry);
    root.append(
      html(
        'div',
        { class: 'dash-state dash-failed', role: 'alert' },
        html('strong', {}, 'No se pudo consultar'),
        html('p', {}, message || 'Esto no significa que no haya registros.'),
        retry,
      ),
    );
  } else if (state === 'empty') {
    root.append(
      html(
        'div',
        { class: 'dash-state dash-empty' },
        html('strong', {}, 'Sin datos todavía'),
        html('p', {}, message || 'La fuente respondió y no tiene registros para mostrar.'),
      ),
    );
  } else root.append(...body);
  liftTables(head, root);
  const distinct =
    !(pageAt instanceof Date) || !(at instanceof Date) || Math.abs(at - pageAt) > 300000;
  if (state === 'failed') root.append(freshness(source, at, 'Último intento '));
  else if (distinct) root.append(freshness(source, at));
  return root;
}
