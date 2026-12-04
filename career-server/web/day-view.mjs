import { agendaLoad } from './section-charts.mjs';
import { loadingState } from './ui-helpers.mjs';
import {
  readCalendar,
  eventsByDay,
  agendaNote,
  agendaEvent,
  CALENDAR_SCHEMA,
} from './calendar.mjs';
import { createFinance } from './finance-view.mjs';
import {
  DAY_SCHEMA,
  sourceLabels,
  sourceTypeLabels,
  directions,
  UUID,
  civilDate,
  today,
  weekStart,
  plusDays,
  boundedPlusDays,
  dateLabel,
  money,
  dayRoute,
  dayHref,
  dayWindow,
  dayRead,
  itemDates,
  validateFinanceDashboard,
  validateDayActionResult,
} from './day-domain.mjs';
const compact = (...a) => a.filter((v) => v !== null && v !== undefined && v !== false);
export function createDay({ content, api, epoch, el, title, p, link, announce }) {
  const E = (tag, attrs, ...nodes) => el(tag, attrs, ...compact(...nodes));
  let active = false,
    grants = [],
    serial = 0,
    pending = null,
    saving = false,
    home = null;
  const finance = createFinance({
    content,
    api,
    epoch,
    el,
    title,
    p,
    link,
    announce,
    externalPendingNotice: ownPendingNotice,
  });
  const route = () => dayRoute(location.hash),
    handles = () => route().valid || finance.handles();
  const canRead = () =>
    active &&
    grants.includes('attention-local:read') &&
    (grants.includes('personal:read') || grants.includes('finance-local:read'));
  const canSnooze = () => active && grants.includes('attention-local:write');
  const canReadSource = (kind) =>
    grants.includes(kind === 'task' ? 'personal:read' : 'finance-local:read');
  const linkTo = (text, href, cls = '') => link(text, href, cls),
    focus = (w) => {
      if (w) content.querySelector('#main-title')?.focus();
    };
  const button = (text, fn, cls = 'secondary', action = '') => {
    const b = E(
      'button',
      { type: 'button', class: cls, ...(action ? { 'data-day-action': action } : {}) },
      text,
    );
    b.addEventListener('click', fn);
    return b;
  };
  const label = (text, input, help) => {
    if (!input.id) input.id = 'app-field-' + crypto.randomUUID();
    const id = input.id + '-help';
    if (help) input.setAttribute('aria-describedby', id);
    return E(
      'div',
      { class: 'ops-field' },
      E('label', { for: input.id }, text),
      input,
      help ? E('small', { id }, help) : null,
    );
  };
  const dateField = (name, value) =>
    E('input', {
      type: 'date',
      id: 'day-' + name,
      name,
      value,
      min: '1900-01-01',
      max: '2200-12-31',
      required: true,
    });
  function navigate(hash, replace = false) {
    if (hash === location.hash) {
      void render({ focusTitle: true });
      return;
    }
    if (replace) {
      const oldURL = location.href;
      history.replaceState(null, '', hash);
      dispatchEvent(new HashChangeEvent('hashchange', { oldURL, newURL: location.href }));
    } else location.hash = hash;
  }
  function permissions(next) {
    grants = [...next];
    active = true;
    dropStalePending();
    finance.permissions(next);
  }
  function leave() {
    serial++;
    home?.dispose();
    home = null;
    finance.leave();
  }
  function reset() {
    leave();
    active = false;
    grants = [];
    pending = null;
    saving = false;
    finance.reset();
  }
  function dropStalePending() {
    if (pending && pending.originEpoch !== epoch()) {
      pending = null;
      saving = false;
    }
  }
  function ownPendingNotice() {
    dropStalePending();
    if (!pending) return null;
    const retry = button(
      saving ? 'Comprobando…' : 'Comprobar posposición',
      () => void save(),
      'secondary',
      'retry',
    );
    retry.disabled = saving || !canSnooze();
    return E(
      'aside',
      { class: 'ops-pending', role: 'status', 'data-day-pending': '' },
      E(
        'p',
        {},
        saving
          ? 'Guardando cuándo mostrar este aviso…'
          : 'La posposición no está confirmada. Comprueba el mismo intento para evitar duplicarlo.',
      ),
      retry,
    );
  }
  function pendingNotice() {
    const own = ownPendingNotice(),
      other = finance.pendingNotice();
    return own && other ? E('div', { 'data-day-pending-group': '' }, own, other) : (own ?? other);
  }
  function sync() {
    dropStalePending();
    for (const b of content.querySelectorAll('[data-day-write]'))
      b.disabled = !canSnooze() || saving || Boolean(pending);
    for (const field of content.querySelectorAll('[data-day-snooze] input'))
      field.disabled = !canSnooze() || saving || Boolean(pending);
    for (const notice of content.querySelectorAll('[data-day-pending]')) {
      const b = notice.querySelector('[data-day-action=retry]');
      if (!b) continue;
      if (!pending) {
        notice.remove();
        continue;
      }
      b.disabled = saving || !canSnooze();
      b.textContent = saving ? 'Comprobando…' : 'Comprobar posposición';
    }
  }
  function submit(action, after) {
    if (!canSnooze()) {
      announce('Esta sesión permite consultar, pero no posponer avisos.', 'error');
      return;
    }
    if (pending || saving) {
      announce('Primero comprueba la posposición pendiente.', 'error');
      return;
    }
    pending = {
      action: Object.freeze({ ...action, idempotency_key: crypto.randomUUID() }),
      after,
      originHash: location.hash,
      originEpoch: epoch(),
    };
    void save();
  }
  const messages = Object.freeze({
    version_conflict: 'La preferencia cambió. Actualiza la vista antes de volver a posponer.',
    source_version_conflict:
      'El registro cambió. Actualiza la vista para decidir sobre su versión actual.',
    source_changed: 'El registro cambió. Actualiza la vista para decidir sobre su versión actual.',
    not_actionable:
      'Este registro ya no necesita ese aviso. Actualiza la vista para comprobar su estado.',
    source_not_actionable:
      'Este registro ya no necesita ese aviso. Actualiza la vista para comprobar su estado.',
    invalid_until: 'Elige una fecha futura válida.',
    request_conflict:
      'Este recibo corresponde a otro cambio. Actualiza la vista antes de intentarlo de nuevo.',
  });
  async function save() {
    dropStalePending();
    if (!active || !pending || saving) return;
    if (!canSnooze()) {
      announce('Esta sesión no permite comprobar la posposición pendiente.', 'error');
      return;
    }
    const attempt = pending,
      at = epoch(),
      hash = location.hash,
      request = serial;
    saving = true;
    sync();
    try {
      const response = await api('/api/day/actions', attempt.action),
        value = await response.json();
      if (!active || at !== epoch() || pending !== attempt) return;
      if (response.ok) {
        validateDayActionResult(value, attempt.action);
        pending = null;
        announce(
          value.outcome === 'duplicate'
            ? 'Posposición confirmada. El mismo intento no se duplicó.'
            : attempt.action.type === 'clear_snooze'
              ? 'El aviso vuelve a mostrarse. El registro original no cambió.'
              : 'Aviso pospuesto. Las fechas y el estado del registro original no cambiaron.',
        );
        if (hash === location.hash && request === serial && hash === attempt.originHash) {
          saving = false;
          if (attempt.after) attempt.after();
          else if (route().valid) void render();
        }
      } else if ([400, 403, 404, 409, 413, 422].includes(response.status)) {
        pending = null;
        const message = Object.hasOwn(messages, value.error)
          ? messages[value.error]
          : 'No se guardó la preferencia. Revisa la fecha y el acceso; el registro original sigue igual.';
        announce(message, 'error');
        if (hash === location.hash && request === serial && hash === attempt.originHash) {
          content.querySelector('.ops-rejected')?.remove();
          (content.querySelector('.ops') ?? content).append(
            E(
              'aside',
              { class: 'ops-notice ops-rejected', role: 'alert' },
              E('p', {}, message),
              button(
                'Actualizar vista',
                () => {
                  if (
                    !active ||
                    epoch() !== attempt.originEpoch ||
                    location.hash !== attempt.originHash
                  )
                    return;
                  if (attempt.after) attempt.after();
                  else if (route().valid) void render({ focusTitle: true });
                },
                'secondary',
                'reload',
              ),
            ),
          );
        }
      } else throw Error('day_save_unconfirmed');
    } catch (error) {
      if (active && at === epoch() && pending === attempt && error.status !== 401) {
        announce('No se pudo confirmar la posposición. Comprueba el mismo intento.', 'error');
        if (
          hash === location.hash &&
          request === serial &&
          hash === attempt.originHash &&
          !content.querySelector('[data-day-action=retry]')
        )
          (content.querySelector('.ops') ?? content).prepend(ownPendingNotice());
      }
    } finally {
      if (active && at === epoch()) {
        saving = false;
        sync();
      }
    }
  }
  function nav(current) {
    return E(
      'nav',
      { class: 'ops-nav', 'aria-label': 'Tu día' },
      linkTo('Atención', '#/attention', current === 'attention' ? 'is-current' : ''),
      linkTo('Agenda', '#/agenda', current === 'agenda' ? 'is-current' : ''),
      grants.includes('personal:read') ? linkTo('Pendientes', '#/tasks') : null,
      grants.includes('finance-local:read') ? linkTo('Cartera', '#/cartera') : null,
      grants.includes('attention:read')
        ? linkTo('Ejemplos', '#/attention/examples', 'ops-nav-secondary')
        : null,
    );
  }
  function frame(heading, description, current, action = null) {
    const agenda = current === 'agenda';
    const root = E(
      'div',
      { class: 'ops', 'data-day-view': current },
      E(
        'header',
        { class: 'ops-heading' },
        E(
          'div',
          {},
          title(heading),
          description ? E('p', { class: 'ops-intro' }, description) : null,
        ),
        action,
      ),
      pendingNotice(),
    );
    content.replaceChildren(root);
    return root;
  }
  function sourceWarnings(value) {
    const lines = [];
    for (const [key, source] of Object.entries(value.sources)) {
      if (!Object.hasOwn(sourceLabels, key)) continue;
      const name = sourceLabels[key];
      if (source.status === 'not_permitted')
        lines.push(name + ': esta sesión no tiene permiso para consultar esta fuente.');
      else if (source.status !== 'available')
        lines.push(name + ': no se pudo consultar. Esto no significa que no haya pendientes.');
    }
    if (value.truncated)
      lines.push(
        'Esta es una vista parcial del intervalo. Abre Pendientes o Cartera para recorrer todos sus registros.',
      );
    return lines.length
      ? E(
          'aside',
          { class: 'ops-notice', 'data-day-source-notice': '', role: 'status' },
          ...lines.map((text) => E('p', {}, text)),
        )
      : null;
  }
  function overdueLabel(due, on) {
    const days = Math.round(
      (Date.parse(on + 'T12:00:00Z') - Date.parse(due + 'T12:00:00Z')) / 86400000,
    );
    return days <= 1 ? 'Venció ayer' : 'Venció hace ' + days + ' días';
  }
  function itemMeta(item) {
    const origin =
      item.sourceType === 'task'
        ? item.area === 'studies'
          ? 'Estudios'
          : null
        : directions[item.direction];
    const nodes = origin ? [E('span', {}, origin)] : [];
    if (item.plannedDate) nodes.push(E('span', {}, 'Planeada ' + dateLabel(item.plannedDate)));
    if (item.dueDate) nodes.push(E('span', {}, 'Vence ' + dateLabel(item.dueDate)));
    if (item.sourceType === 'task' && item.priority === 'high')
      nodes.push(E('span', {}, 'Prioridad alta'));
    if (item.sourceType === 'obligation')
      nodes.push(E('span', {}, money(item.remainingMinor, item.currency) + ' pendiente'));
    return E('div', { class: 'ops-item-meta' }, ...nodes);
  }
  function snoozeControl(item, on, refresh) {
    if (!canSnooze() || !canReadSource(item.sourceType)) return null;
    const preference = item.preference;
    const expectedVersion = preference?.version ?? 0;
    const common = {
      sourceType: item.sourceType,
      sourceId: item.sourceId,
      expectedSourceVersion: item.sourceVersion,
      expectedVersion,
    };
    if (item.snoozed) {
      const clear = button(
        'Volver a mostrar',
        () => submit({ type: 'clear_snooze', ...common, until: null }, refresh),
        'secondary',
        'clear-snooze',
      );
      clear.setAttribute('data-day-write', '');
      return E(
        'div',
        { class: 'ops-snooze-state' },
        E('p', {}, 'Pospuesto hasta ' + dateLabel(preference.snoozedUntil)),
        clear,
      );
    }
    if (on === '2200-12-31')
      return E(
        'p',
        { class: 'ops-muted' },
        'No hay una fecha posterior dentro del intervalo permitido.',
      );
    const next = boundedPlusDays(on, 1),
      input = dateField('until-' + item.sourceType + '-' + item.sourceId, next);
    input.min = next;
    const b = E(
      'button',
      { type: 'submit', class: 'secondary', 'data-day-write': '', 'data-day-action': 'snooze' },
      'Posponer aviso',
    );
    const form = E(
      'form',
      { class: 'ops-snooze-form', 'data-day-snooze': item.id },
      label('Mostrar a partir de', input, 'Sólo se pospone el aviso; no cambia el vencimiento.'),
      b,
    );
    form.addEventListener('submit', (e) => {
      e.preventDefault();
      if (form.reportValidity())
        submit({ type: 'snooze_item', ...common, until: input.value }, refresh);
    });
    return E('details', { class: 'ops-snooze' }, E('summary', {}, 'Posponer aviso'), form);
  }
  function itemCard(item, on, refresh, { compactView = false } = {}) {
    const row = E(
      'article',
      {
        class: compactView ? 'ops-day-item ops-day-item-compact' : 'ops-day-item',
        'data-day-record': item.id,
        'data-source-id': item.sourceId,
        'data-source-version': String(item.sourceVersion),
        'data-source-type': item.sourceType,
      },
      E(
        'div',
        { class: 'ops-item-top' },
        linkTo(item.title, item.href, 'ops-item-title'),
        item.dueDate && item.dueDate < on
          ? E('span', { class: 'ops-date-flag' }, overdueLabel(item.dueDate, on))
          : null,
      ),
      itemMeta(item),
    );
    if (item.preferenceStale)
      row.append(
        E(
          'p',
          { class: 'ops-meta' },
          'El registro cambió desde la posposición anterior; el aviso vuelve a estar visible.',
        ),
      );
    if (!compactView)
      row.append(
        E(
          'div',
          { class: 'ops-item-actions' },
          linkTo(
            item.sourceType === 'task' ? 'Abrir pendiente' : 'Abrir registro de Cartera',
            item.href,
            'ops-text-link',
          ),
          snoozeControl(item, on, refresh),
        ),
      );
    return row;
  }
  function selectedLink(text, href, selected) {
    const link = linkTo(text, href, selected ? 'is-current' : '');
    if (selected) link.setAttribute('aria-current', 'true');
    return link;
  }
  function sourceFilter(r) {
    return E(
      'nav',
      { class: 'ops-tabs', 'aria-label': 'Filtrar por fuente' },
      selectedLink('Todo', dayHref(r, { source: '' }), !r.source),
      grants.includes('personal:read')
        ? selectedLink('Pendientes', dayHref(r, { source: 'task' }), r.source === 'task')
        : null,
      grants.includes('finance-local:read')
        ? selectedLink('Cartera', dayHref(r, { source: 'obligation' }), r.source === 'obligation')
        : null,
    );
  }
  function attentionItems(value, r) {
    return value.items
      .filter((item) => !r.source || item.sourceType === r.source)
      .filter((item) =>
        r.filter === 'snoozed'
          ? item.snoozed
          : r.filter === 'all'
            ? true
            : !item.snoozed &&
              (r.filter === 'today'
                ? Boolean(
                    (item.dueDate && item.dueDate <= value.today) ||
                    (item.plannedDate && item.plannedDate <= value.today),
                  )
                : !Boolean(
                    (item.dueDate && item.dueDate <= value.today) ||
                    (item.plannedDate && item.plannedDate <= value.today),
                  ) &&
                  Boolean(
                    (item.dueDate && item.dueDate > value.today) ||
                    (item.plannedDate && item.plannedDate > value.today),
                  )),
      );
  }
  function drawAttention(value, r, wantFocus) {
    const root = frame(
      'Atención',
      null,
      'attention',
      button('Actualizar', () => void render({ focusTitle: true }), 'secondary', 'refresh'),
    );
    const tabs = E(
      'nav',
      { class: 'ops-tabs', 'aria-label': 'Cuándo mostrar avisos' },
      ...Object.entries({
        today: 'Hoy y vencimientos',
        upcoming: 'Próximos',
        snoozed: 'Pospuestos',
        all: 'Todo el intervalo',
      }).map(([key, text]) =>
        linkTo(text, dayHref(r, { filter: key }), r.filter === key ? 'is-current' : ''),
      ),
    );
    const items = attentionItems(value, r);
    root.append(
      ...compact(
        sourceWarnings(value),
        E('div', { class: 'ui-filter-row' }, tabs, sourceFilter(r)),
        value.truncated
          ? E('p', { class: 'ops-view-count' }, 'Vista parcial · ' + items.length + ' avisos')
          : null,
        items.length
          ? E(
              'div',
              { class: 'ops-attention-list' },
              ...items.map((item) => itemCard(item, value.today, () => void render())),
            )
          : E(
              'section',
              { class: 'ops-empty' },
              E(
                'h2',
                {},
                r.filter === 'snoozed'
                  ? 'No hay avisos pospuestos en esta vista.'
                  : 'No hay avisos en esta vista.',
              ),
            ),
      ),
    );
    sync();
    focus(wantFocus);
  }
  function advance(day, mode, step) {
    if (mode === 'day') return plusDays(day, step);
    if (mode === 'week') return plusDays(day, step * 7);
    const d = new Date(day.slice(0, 7) + '-01T12:00:00Z');
    d.setUTCMonth(d.getUTCMonth() + step);
    const v = d.toISOString().slice(0, 10);
    return civilDate(v) ? v : null;
  }
  function agendaEntry(item, day) {
    const task = item.sourceType === 'task';
    const labels = compact(
      item.plannedDate === day ? E('span', { class: 'agenda-planned' }, 'Planeada') : null,
      item.dueDate === day ? E('span', { class: 'agenda-due' }, 'Vence') : null,
      task ? null : E('span', {}, money(item.remainingMinor, item.currency)),
      item.snoozed ? E('span', {}, 'Aviso pospuesto') : null,
    );
    return E(
      'li',
      {
        'data-day-record': item.id,
        'data-source-id': item.sourceId,
        'data-source-version': String(item.sourceVersion),
        'data-source-type': item.sourceType,
      },
      linkTo(item.title, item.href),
      E('div', { class: 'agenda-entry-meta' }, ...labels),
    );
  }
  // The calendar's events of the day come first; they are not records of this space.
  function agendaDay(day, items, value, r, incomplete, events = [], calendar = null) {
    const current = day === value.today;
    const outside = r.mode === 'month' && day.slice(0, 7) !== r.date.slice(0, 7);
    const time = E(
      'time',
      { datetime: day, 'aria-current': current ? 'date' : null },
      dateLabel(day, { weekday: 'long' }),
    );
    return E(
      'section',
      {
        class: 'ops-agenda-day',
        'data-agenda-date': day,
        'data-today': String(current),
        'data-outside-month': String(outside),
      },
      E('h2', {}, time, current ? E('span', { class: 'agenda-today' }, 'Hoy') : null),
      items.length || events.length
        ? E(
            'ul',
            {},
            ...events.map((event) => agendaEvent({ E, event, calendar })),
            ...items.map((item) => agendaEntry(item, day)),
          )
        : E(
            'p',
            { class: 'ops-agenda-empty' },
            incomplete ? 'Sin fechas en el corte disponible' : 'Sin registros',
          ),
    );
  }
  function drawAgenda(value, r, wantFocus, calendar = null) {
    const events = r.source ? new Map() : eventsByDay(calendar, value.from, value.to);
    const root = frame(
      'Agenda',
      null,
      'agenda',
      button('Actualizar', () => void render({ focusTitle: true }), 'secondary', 'refresh'),
    );
    const date = dateField('date', r.date);
    const form = E(
      'form',
      { class: 'ops-calendar-controls' },
      label('Fecha de referencia', date),
      E('button', { type: 'submit', class: 'secondary' }, 'Abrir fecha'),
    );
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      if (form.reportValidity()) navigate(dayHref(r, { date: date.value }));
    });
    const datePicker = E(
      'details',
      { class: 'agenda-date-picker' },
      E('summary', {}, 'Ir a una fecha'),
      form,
    );
    const views = E(
      'nav',
      { class: 'ops-tabs', 'aria-label': 'Vista de agenda' },
      ...Object.entries({ day: 'Día', week: 'Semana', month: 'Mes' }).map(([key, text]) =>
        selectedLink(text, dayHref(r, { mode: key }), r.mode === key),
      ),
    );
    const rangeOptions = { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' };
    const range = new Intl.DateTimeFormat('es-MX', rangeOptions);
    const at = (day) => new Date(day + 'T12:00:00Z');
    const period =
      r.mode === 'month'
        ? new Intl.DateTimeFormat('es-MX', {
            month: 'long',
            year: 'numeric',
            timeZone: 'UTC',
          }).format(at(r.date))
        : range.formatRange(at(value.from), at(value.to));
    const intervalLink = (label, step) => {
      let target;
      try {
        target = advance(r.date, r.mode, step);
      } catch {
        return null;
      }
      return target ? linkTo(label, dayHref(r, { date: target }), 'secondary') : null;
    };
    const earlier = intervalLink('Anterior', -1),
      later = intervalLink('Siguiente', 1);
    root.append(
      ...compact(
        sourceWarnings(value),
        E('div', { class: 'ops-agenda-toolbar agenda-toolbar' }, views, datePicker),
        E(
          'nav',
          { class: 'ops-period-controls agenda-period', 'aria-label': 'Cambiar intervalo' },
          E('p', { class: 'agenda-range' }, period),
          E(
            'div',
            { class: 'agenda-period-actions' },
            earlier,
            linkTo('Hoy', dayHref(r, { date: value.today }), 'secondary'),
            later,
          ),
        ),
        sourceFilter(r),
      ),
    );

    const byDate = new Map();
    for (const item of value.items) {
      if (r.source && item.sourceType !== r.source) continue;
      for (const day of itemDates(item)) {
        if (!byDate.has(day)) byDate.set(day, []);
        byDate.get(day).push(item);
      }
    }
    const visibleSources = r.source
      ? [r.source === 'task' ? 'personal' : 'finance']
      : Object.keys(sourceLabels);
    const incomplete =
      value.truncated ||
      visibleSources.some((source) => value.sources[source].status !== 'available');
    const grid = E('div', { class: 'ops-agenda-grid', 'data-agenda-mode': r.mode });
    const empty = [];
    for (let day = value.from; ; day = plusDays(day, 1)) {
      const items = byDate.get(day) ?? [],
        dayEvents = events.get(day) ?? [];
      const entry = agendaDay(day, items, value, r, incomplete, dayEvents, calendar);
      if (items.length || dayEvents.length || r.mode === 'day' || day === value.today)
        grid.append(entry);
      else empty.push(entry);
      if (day === value.to) break;
    }
    if (!grid.children.length) {
      grid.append(
        E(
          'p',
          { class: 'ops-agenda-empty agenda-period-empty' },
          incomplete
            ? 'En el corte disponible no aparecen fechas para este intervalo.'
            : 'No hay fechas registradas en este intervalo.',
        ),
      );
    }
    if (r.mode === 'week') {
      const loadDays = [];
      for (let day = value.from; ; day = plusDays(day, 1)) {
        const items = byDate.get(day) ?? [];
        loadDays.push({
          date: day,
          planned: items.filter((i) => i.plannedDate === day).length,
          due: items.filter((i) => i.dueDate === day).length,
        });
        if (day === value.to) break;
      }
      const load = agendaLoad(loadDays, value.today);
      if (load) root.append(load);
    }
    // Where the events come from, right above the days, after the week's chart.
    const note = r.source ? null : agendaNote({ E, calendar, from: value.from, to: value.to });
    if (note) root.append(note);
    root.append(grid);
    if (empty.length)
      root.append(
        E(
          'details',
          { class: 'agenda-empty-dates' },
          E(
            'summary',
            {},
            (incomplete ? 'Días sin registros en el corte' : 'Días sin registros') +
              ' (' +
              empty.length +
              ')',
          ),
          ...empty,
        ),
      );
    sync();
    focus(wantFocus);
  }
  async function render({ focusTitle = false } = {}) {
    home?.dispose();
    home = null;
    if (finance.handles()) return finance.render({ focusTitle });
    finance.leave();
    const r = route(),
      at = epoch(),
      request = ++serial,
      hash = location.hash,
      current = () => active && at === epoch() && serial === request && hash === location.hash;
    if (!active) return;
    if (!canRead()) {
      content.replaceChildren(
        title('Tu día no está disponible'),
        p('Esta sesión no permite consultar estas fuentes locales.'),
      );
      return;
    }
    if (!r.valid) {
      content.replaceChildren(title('Página no encontrada'), linkTo('Volver a Inicio', '#/home'));
      return;
    }
    content.replaceChildren(
      loadingState({
        el: E,
        title,
        heading: r.view === 'agenda' ? 'Agenda' : 'Atención',
        message: 'Consultando tus registros locales…',
      }),
    );
    try {
      const window =
        r.view === 'agenda' ? dayWindow(r) : { from: today(), to: boundedPlusDays(today(), 7) };
      const [value, calendar] = await Promise.all([
        dayRead(api, { view: r.view, today: today(), ...window }),
        r.view === 'agenda'
          ? readCalendar(api).catch(() => ({
              status: 200,
              schema: CALENDAR_SCHEMA,
              state: 'invalid',
              calendars: [],
              events: [],
            }))
          : null,
      ]);
      if (current())
        r.view === 'agenda'
          ? drawAgenda(value, r, focusTitle, calendar)
          : drawAttention(value, r, focusTitle);
    } catch (error) {
      if (!current() || error.status === 401) return;
      const root = frame(
        'Tu día no está disponible',
        'No pudimos cargar los avisos. Vuelve a intentarlo.',
        r.view,
      );
      root.append(
        button(
          'Reintentar consulta',
          () => void render({ focusTitle: true }),
          'secondary',
          'retry-read',
        ),
      );
      focus(focusTitle);
    }
  }
  function financialSummary(value) {
    if (value.sources.finance.status !== 'available')
      return E(
        'section',
        {},
        E('h2', {}, 'Cartera personal'),
        E(
          'p',
          { class: 'ops-muted' },
          value.sources.finance.status === 'not_permitted'
            ? 'Esta sesión no permite consultar Cartera.'
            : 'No se pudo consultar. No equivale a que no tengas registros.',
        ),
      );
    const data = value.financeDashboard;
    if (!data)
      return E(
        'section',
        {},
        E('h2', {}, 'Cartera personal'),
        linkTo('Revisar tus registros', '#/cartera', 'ops-text-link'),
      );
    validateFinanceDashboard(data);
    return E(
      'section',
      {},
      E('h2', {}, 'Cartera personal'),
      data.totals.length
        ? E(
            'ul',
            { class: 'ops-money-totals ops-money-totals-compact' },
            ...data.totals.map((row) =>
              E(
                'li',
                {},
                E('span', {}, directions[row.direction] + ' · ' + row.currency),
                E('strong', {}, money(row.remainingMinor, row.currency)),
              ),
            ),
          )
        : E('p', { class: 'ops-muted' }, 'Todavía no hay importes capturados aquí.'),
      linkTo('Abrir Cartera', '#/cartera', 'ops-text-link'),
    );
  }
  async function renderHome({ mount = content, focusTitle = false, refresh = null } = {}) {
    home?.dispose();
    home = null;
    finance.leave();
    const at = epoch(),
      request = ++serial,
      hash = location.hash,
      current = () => active && at === epoch() && serial === request && hash === location.hash;
    if (!canRead()) {
      mount.replaceChildren(
        title('Tu día'),
        p('Esta sesión no permite consultar tu organización local.'),
      );
      return null;
    }
    const reload = refresh ?? (() => void renderHome({ mount, focusTitle: true }));
    mount.replaceChildren(
      E(
        'div',
        { class: 'ops' },
        title('Tu día'),
        p('Consultando tus registros locales…', 'ops-intro'),
      ),
    );
    try {
      const value = await dayRead(api, {
        view: 'home',
        today: today(),
        from: today(),
        to: boundedPlusDays(today(), 7),
      });
      if (!current()) return null;
      const visible = value.items.filter((item) => !item.snoozed),
        due = visible.filter(
          (item) =>
            (item.dueDate && item.dueDate <= value.today) ||
            (item.plannedDate && item.plannedDate <= value.today),
        ),
        focal = due[0] ?? visible[0] ?? null;
      const localGap =
        value.truncated ||
        Object.keys(sourceLabels).some((key) => value.sources[key].status !== 'available');
      const agendaHref = dayHref({ view: 'agenda', date: value.today, mode: 'week', source: '' });
      const root = E(
        'div',
        { class: 'ops ops-home', 'data-day-view': 'home' },
        E(
          'header',
          { class: 'ops-home-heading' },
          E(
            'div',
            {},
            E('h1', { id: 'main-title', tabindex: '-1' }, 'Tu día'),
            E(
              'p',
              { class: 'ops-date' },
              E(
                'time',
                { datetime: value.today },
                dateLabel(value.today, { weekday: 'long', month: 'long' }),
              ),
            ),
          ),
          E(
            'div',
            { class: 'ops-home-tools' },
            button('Actualizar', reload, 'secondary', 'refresh'),
          ),
        ),
        pendingNotice(),
        sourceWarnings(value),
      );
      const main = E(
        'section',
        { class: 'ops-home-focus', 'aria-labelledby': 'home-next-action-title' },
        E(
          'div',
          { class: 'ops-section-head' },
          E('h2', { id: 'home-next-action-title' }, 'Siguiente acción'),
          linkTo('Ver Atención', '#/attention', 'ops-text-link'),
        ),
        focal
          ? E(
              'div',
              {},
              linkTo(focal.title, focal.href, 'ops-focal-title'),
              itemMeta(focal),
              focal.preferenceStale
                ? E(
                    'p',
                    { class: 'ops-meta' },
                    'El registro cambió desde la posposición anterior; su aviso vuelve a estar visible.',
                  )
                : null,
              E(
                'div',
                { class: 'ops-item-actions' },
                linkTo(
                  focal.sourceType === 'task' ? 'Abrir pendiente' : 'Revisar registro',
                  focal.href,
                  'primary',
                ),
                snoozeControl(focal, value.today, reload),
              ),
            )
          : E(
              'div',
              { class: 'ops-empty' },
              E(
                'h3',
                {},
                localGap
                  ? 'Revisa el estado de tus fuentes.'
                  : 'No hay avisos visibles en este intervalo.',
              ),
              E(
                'p',
                {},
                localGap
                  ? 'Parte de tus registros no está disponible. No podemos confirmar si hay pendientes.'
                  : 'Puedes capturar un pendiente o revisar otra fecha. Los avisos pospuestos conservan sus fechas originales.',
              ),
              E(
                'div',
                { class: 'ops-item-actions' },
                grants.includes('personal:write')
                  ? linkTo('Capturar pendiente', '#/tasks/new', 'primary')
                  : null,
                grants.includes('finance-local:write')
                  ? linkTo('Crear registro de Cartera', '#/cartera/new', 'secondary')
                  : null,
                linkTo('Revisar avisos', '#/attention?filter=all', 'secondary'),
              ),
            ),
      );
      if (focal) {
        main.dataset.dayRecord = focal.id;
        main.dataset.sourceId = focal.sourceId;
        main.dataset.sourceVersion = String(focal.sourceVersion);
        main.dataset.sourceType = focal.sourceType;
      }
      const primary = E('div', { class: 'ops-home-primary' }, main);
      const rest = visible.filter((item) => item.id !== focal?.id).slice(0, 5);
      primary.append(
        E(
          'section',
          { class: 'ops-home-next', 'aria-labelledby': 'home-week-title' },
          E(
            'div',
            { class: 'ops-section-head' },
            E('h2', { id: 'home-week-title' }, 'En estos días'),
            linkTo('Ver agenda', agendaHref, 'ops-text-link'),
          ),
          E(
            'p',
            { class: 'ops-home-range' },
            'Hasta ' +
              dateLabel(value.to) +
              ' y fechas anteriores por revisar.' +
              (value.truncated ? ' Vista parcial.' : ''),
          ),
          rest.length
            ? E(
                'div',
                { class: 'ops-home-next-list' },
                ...rest.map((item) => itemCard(item, value.today, reload, { compactView: true })),
              )
            : E(
                'p',
                { class: 'ops-muted' },
                localGap
                  ? 'No hay más avisos disponibles para mostrar. Las fuentes sin consultar no se cuentan como vacías.'
                  : 'No hay más avisos visibles en el intervalo cargado.',
              ),
          linkTo('Ver todos los avisos', '#/attention?filter=all', 'ops-text-link'),
        ),
      );
      const context = E(
        'aside',
        { class: 'ops-home-context', 'aria-label': 'Contexto de tu día' },
        financialSummary(value),
      );
      const projects = value.personalDashboard?.activeProjects;
      if (projects && Array.isArray(projects.items))
        context.append(
          E(
            'section',
            { class: 'ops-home-projects' },
            E(
              'div',
              { class: 'ops-section-head' },
              E('h2', {}, 'Tus proyectos'),
              linkTo('Ver proyectos', '#/projects', 'ops-text-link'),
            ),
            projects.items.length
              ? E(
                  'ul',
                  { class: 'ops-project-list' },
                  ...projects.items.slice(0, 3).map((project) => {
                    if (!UUID.test(project.id) || typeof project.title !== 'string')
                      throw Error('day_project');
                    return E(
                      'li',
                      {},
                      linkTo(project.title, '#/projects/' + project.id),
                      project.outcome ? E('p', {}, project.outcome) : null,
                    );
                  }),
                )
              : E('p', { class: 'ops-muted' }, 'Tus proyectos aparecerán aquí cuando los crees.'),
          ),
        );
      if (grants.includes('personal:read'))
        context.append(
          E(
            'section',
            { class: 'ops-home-plan' },
            E('h2', {}, 'Planificar y revisar'),
            E(
              'nav',
              { 'aria-label': 'Planificación personal' },
              linkTo('Planificar tareas', '#/plan', 'ops-text-link'),
              linkTo('Revisión semanal', '#/review', 'ops-text-link'),
            ),
          ),
        );
      root.append(
        E('div', { class: 'ops-home-grid' }, primary, context),
        E(
          'details',
          { class: 'ops-source-disclosure' },
          E('summary', {}, 'Estado de la información'),
          E(
            'p',
            {},
            'Estos son datos de prueba guardados en este equipo. Career y Estudios reales todavía no están conectados.',
          ),
          E(
            'p',
            {},
            'Puedes revisar los ejemplos en sus secciones. Una fuente sin conectar no significa que no tengas registros.',
          ),
          E(
            'div',
            { class: 'ops-source-links' },
            linkTo('Career', '#/career'),
            linkTo('Estudios', '#/studies'),
            linkTo('Sistema', '#/system'),
          ),
        ),
      );
      mount.replaceChildren(root);
      if (focusTitle) root.querySelector('#main-title')?.focus();
      home = {
        root,
        dispose() {
          root.remove();
        },
      };
      sync();
      return home;
    } catch (error) {
      if (!current() || error.status === 401) return null;
      mount.replaceChildren(
        E(
          'div',
          { class: 'ops' },
          title('Tu día no está disponible'),
          p('No pudimos cargar esta vista. Vuelve a intentarlo.', 'ops-intro'),
          button('Reintentar consulta', reload, 'secondary', 'retry-read'),
        ),
      );
      return null;
    }
  }
  return { handles, render, renderHome, permissions, leave, reset, pendingNotice };
}
