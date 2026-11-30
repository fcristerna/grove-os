import { loadingInline } from './ui-helpers.mjs';
import {
  civilDate,
  dateLabel,
  entityViews,
  recordHref,
  taskStatuses,
  today,
  validatePage,
  workspaceRead,
} from './workspace-domain.mjs';

const sections = {
  studies: [
    ['', 'Resumen'],
    ['tasks', 'Pendientes'],
    ['calendar', 'Calendario'],
    ['schedule', 'Horario'],
  ],
  studio: [
    ['', 'Resumen'],
    ['projects', 'Proyectos'],
    ['tasks', 'Pendientes'],
    ['notes', 'Notas'],
    ['drafts', 'Borradores'],
  ],
};

function route() {
  const [path, query = ''] = location.hash.slice(2).split('?');
  const [area, view = '', ...rest] = path.split('/');
  const params = new URLSearchParams(query);
  const month = params.get('month');
  return {
    area,
    view,
    valid:
      !rest.length && Object.hasOwn(sections, area) && sections[area].some(([key]) => key === view),
    cursor: params.get('cursor'),
    month: civilDate(month + '-01') ? month : today().slice(0, 7),
  };
}

function href(area, view = '', month = '', cursor = '') {
  const params = new URLSearchParams();
  if (month) params.set('month', month);
  if (cursor) params.set('cursor', cursor);
  return '#/' + area + (view ? '/' + view : '') + (params.size ? '?' + params : '');
}

export function createAreas({ content, api, epoch, el, title, p, link }) {
  let active = false,
    grants = [],
    serial = 0;
  const E = (tag, attrs, ...nodes) =>
    el(tag, attrs, ...nodes.filter((v) => v !== null && v !== undefined && v !== false));
  const action = (label, url) => link(label, url, 'workspace-text-link');

  function rows(records) {
    return E(
      'ul',
      { class: 'workspace-rows' },
      ...records.map((row) =>
        E(
          'li',
          { 'data-workspace-record': row.id, 'data-version': row.version },
          link(row.title, recordHref(row.entity, row.id), 'workspace-row-title'),
          row.entity === 'task'
            ? p(
                [
                  row.status !== 'pending' ? taskStatuses[row.status] : null,
                  row.plannedDate ? 'Planeada ' + dateLabel(row.plannedDate) : null,
                  row.dueDate ? 'Vence ' + dateLabel(row.dueDate) : null,
                ]
                  .filter(Boolean)
                  .join(' · '),
                'workspace-meta',
              )
            : null,
        ),
      ),
    );
  }

  function studyRows(records, month) {
    const rows = E('ul', { class: 'workspace-rows study-rows' });
    let lastDay;
    for (const record of records) {
      const datePairs = [
        ['plannedDate', 'Planeada'],
        ['dueDate', 'Vence'],
      ];
      const details = [];
      for (const [key, label] of datePairs) {
        if (!record[key]) continue;
        if (details.length) details.push(' · ');
        const stamp = E('time', { datetime: record[key] }, dateLabel(record[key]));
        details.push(
          E(
            'span',
            { class: key === 'dueDate' ? 'study-due' : 'study-planned' },
            label + ' ',
            stamp,
          ),
        );
      }
      const anchor = link(
        record.title,
        recordHref(record.entity, record.id),
        'workspace-row-title',
      );
      const body = E(
        'div',
        { class: 'study-item-body' },
        anchor,
        details.length ? E('p', { class: 'workspace-meta study-dates' }, ...details) : null,
      );
      const status =
        record.status !== 'pending'
          ? E('span', { class: 'study-status' }, taskStatuses[record.status])
          : null;
      const row = E(
        'li',
        { 'data-workspace-record': record.id, 'data-version': record.version },
        body,
        status,
      );
      if (month) {
        // Match the reader's first date in this month, including a due date before a planned date.
        const day = datePairs
          .map(([key]) => record[key])
          .filter((value) => value?.startsWith(month + '-'))
          .sort()[0];
        const stamp = E('span', { class: 'study-date-stamp', 'aria-hidden': 'true' });
        if (day && day !== lastDay) {
          stamp.append(
            E('span', {}, String(Number(day.slice(-2)))),
            E(
              'small',
              {},
              dateLabel(day, { weekday: 'short', day: undefined, month: undefined }).replace(
                '.',
                '',
              ),
            ),
          );
          row.classList.add('study-date-break');
        }
        lastDay = day;
        row.prepend(stamp);
      }
      rows.append(row);
    }
    return rows;
  }

  function monthCalendar(r, page, agenda) {
    const start = new Date(r.month + '-01T12:00:00Z');
    const firstColumn = (start.getUTCDay() + 6) % 7;
    const days = new Date(
      Date.UTC(start.getUTCFullYear(), start.getUTCMonth() + 1, 0),
    ).getUTCDate();
    const currentDay = today();
    const marks = new Map();
    for (const record of page.items) {
      for (const kind of ['plannedDate', 'dueDate']) {
        const day = record[kind];
        if (!day?.startsWith(r.month + '-')) continue;
        if (!marks.has(day)) marks.set(day, { record, plannedDate: false, dueDate: false });
        marks.get(day)[kind] = true;
      }
    }
    const monthName = new Intl.DateTimeFormat('es-MX', { month: 'long', timeZone: 'UTC' }).format(
      start,
    );
    const monthLabel = monthName[0].toUpperCase() + monthName.slice(1);
    function step(offset, label) {
      const neighbor = new Date(Date.UTC(start.getUTCFullYear(), start.getUTCMonth() + offset, 1));
      const month = neighbor.toISOString().slice(0, 7);
      if (!civilDate(month + '-01')) return null;
      const arrow = link(offset < 0 ? '‹' : '›', href(r.area, r.view, month), 'study-step');
      arrow.setAttribute('aria-label', label);
      arrow.title = label;
      return arrow;
    }
    const heading = E(
      'h2',
      { id: 'study-month-heading' },
      monthLabel,
      ' ',
      E('span', {}, String(start.getUTCFullYear())),
    );
    const controls = E(
      'div',
      { class: 'study-month-heading' },
      heading,
      E('div', { class: 'study-month-steps' }, step(-1, 'Mes anterior'), step(1, 'Mes siguiente')),
    );
    const table = E(
      'table',
      { class: 'study-days', 'aria-labelledby': heading.id },
      E(
        'thead',
        {},
        E(
          'tr',
          {},
          ...['Lunes', 'Martes', 'Miércoles', 'Jueves', 'Viernes', 'Sábado', 'Domingo'].map(
            (name) => E('th', { scope: 'col', 'aria-label': name }, name.slice(0, 2)),
          ),
        ),
      ),
    );
    const body = E('tbody', {});
    for (let cell = 0; cell < Math.ceil((firstColumn + days) / 7) * 7; cell++) {
      if (cell % 7 === 0) body.append(E('tr', {}));
      const td = E('td', {});
      body.lastChild.append(td);
      const number = cell - firstColumn + 1;
      if (number < 1 || number > days) continue;
      const day = r.month + '-' + String(number).padStart(2, '0');
      const mark = marks.get(day);
      const date = E('time', { datetime: day }, String(number));
      const attrs = { class: 'study-day', 'aria-current': day === currentDay ? 'date' : null };
      if (!mark) {
        td.append(E('span', attrs, date));
        continue;
      }
      const types = [mark.plannedDate ? 'planeación' : '', mark.dueDate ? 'vencimiento' : '']
        .filter(Boolean)
        .join(' y ');
      const button = E(
        'button',
        {
          ...attrs,
          type: 'button',
          'aria-label': dateLabel(day) + ', ' + types + '. Ir al primer pendiente de esta fecha.',
        },
        date,
        E(
          'span',
          { class: 'study-day-marks', 'aria-hidden': 'true' },
          mark.plannedDate ? E('i', { class: 'study-mark-plan' }) : null,
          mark.dueDate ? E('i', { class: 'study-mark-due' }) : null,
        ),
      );
      button.addEventListener('click', () => {
        const link = agenda.querySelector(
          '[data-workspace-record="' + mark.record.id + '"] .workspace-row-title',
        );
        link?.focus();
      });
      td.append(button);
    }
    table.append(body);
    const legend = E(
      'div',
      { class: 'study-legend' },
      E('span', {}, E('i', { class: 'study-mark-plan', 'aria-hidden': 'true' }), 'Planeación'),
      E('span', {}, E('i', { class: 'study-mark-due', 'aria-hidden': 'true' }), 'Vencimiento'),
    );
    return E(
      'section',
      { class: 'study-month', 'aria-labelledby': heading.id },
      controls,
      table,
      page.items.length ? legend : null,
      page.total > page.items.length
        ? p('Las marcas corresponden a esta página.', 'study-page-note')
        : null,
      E(
        'details',
        { class: 'study-month-picker' },
        E('summary', {}, 'Ir a otro mes'),
        calendarForm(r),
      ),
    );
  }

  function studyAgenda(r, page) {
    const agenda = E(
      'section',
      { class: 'app-section study-agenda' },
      E(
        'div',
        { class: 'workspace-section-head' },
        E('h2', {}, 'Fechas de tus pendientes'),
        action('Abrir Agenda', '#/agenda'),
      ),
      page.items.length
        ? studyRows(page.items, r.month)
        : p('No hay pendientes con fecha en este mes.', 'workspace-muted'),
    );
    const pages = pager(page, r);
    if (pages) agenda.append(pages);
    return E('div', { class: 'study-calendar' }, monthCalendar(r, page, agenda), agenda);
  }

  function list(heading, page, empty, tools, studyTasks = false) {
    return E(
      'section',
      { class: 'app-section' },
      E('div', { class: 'workspace-section-head' }, E('h2', {}, heading), tools),
      page.items.length
        ? studyTasks
          ? studyRows(page.items)
          : rows(page.items)
        : p(empty, 'workspace-muted'),
    );
  }

  function pager(page, r) {
    if (!page.nextCursor && !r.cursor) return null;
    const month = r.view === 'calendar' ? r.month : '';
    return E(
      'nav',
      { class: 'workspace-pagination', 'aria-label': 'Páginas de ' + r.view },
      p('Mostrando ' + page.items.length + ' de ' + page.total + '.', 'workspace-page-count'),
      r.cursor ? link('Primera página', href(r.area, r.view, month), 'secondary') : null,
      page.nextCursor
        ? link('Siguiente página', href(r.area, r.view, month, page.nextCursor), 'secondary')
        : null,
    );
  }

  function calendarForm(r) {
    const input = E('input', {
      id: 'studies-calendar-month',
      name: 'month',
      type: 'month',
      required: '',
      min: '1900-01',
      max: '2200-12',
    });
    input.value = r.month;
    const form = E(
      'form',
      { class: 'workspace-week-controls study-month-jump' },
      E('label', { for: input.id }, E('span', { class: 'study-sr-only' }, 'Ir al mes'), input),
      E('button', { type: 'submit', class: 'secondary' }, 'Ver mes'),
    );
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      if (form.reportValidity() && civilDate(input.value + '-01'))
        location.hash = href(r.area, r.view, input.value);
    });
    return form;
  }

  async function render({ focusTitle = false } = {}) {
    if (!active) return;
    const r = route(),
      study = r.area === 'studies',
      name = study ? 'Estudios' : 'Studio';
    const at = epoch(),
      request = ++serial,
      hash = location.hash;
    const current = () => active && request === serial && at === epoch() && hash === location.hash;
    const nav = E(
      'nav',
      { class: 'workspace-nav', 'aria-label': name },
      ...sections[r.area]
        .filter(([key]) => key !== 'schedule' || r.view === 'schedule')
        .map(([key, label]) =>
          E(
            'a',
            {
              href: href(r.area, key),
              class: r.view === key ? 'is-current' : '',
              'aria-current': r.view === key ? 'page' : null,
            },
            label,
          ),
        ),
    );
    const header = E('header', { class: 'workspace-heading' }, E('div', {}, title(name)));
    const root = E(
      'div',
      { class: study ? 'workspace app-area study-area' : 'workspace app-area' },
      ...(study ? [header, nav] : [nav, header]),
    );
    content.replaceChildren(root);
    const disclosure = E(
      'details',
      { class: 'app-source-note ui-source-disclosure' },
      E('summary', {}, study ? 'Calendario académico sin conectar' : 'Conexiones de Studio'),
      p(
        study
          ? 'Los pendientes de esta sección los creas tú. La fuente académica no está conectada.'
          : 'Puedes gestionar tus proyectos aquí. Las fuentes compartidas no están conectadas.',
      ),
      action('Ver información', '#/information'),
    );
    const loading = loadingInline(E, 'Consultando…');
    root.append(loading);
    const read = async (entity, limit, filters = {}) =>
      validatePage(
        await workspaceRead(api, 'read', {
          view: entityViews[entity],
          limit,
          filters: {
            archived: false,
            area: r.area,
            ...(entity === 'task' ? { status: 'open' } : {}),
            ...filters,
          },
          ...(r.cursor && r.view ? { cursor: r.cursor } : {}),
        }),
        entity,
      );
    const create = (text, path) =>
      grants.includes('personal:write') ? action(text, '#/' + path + '/new?area=' + r.area) : null;
    const titles = {
      task: study ? 'Pendientes de Estudios' : 'Próximos pasos',
      project: study ? 'Proyectos de aprendizaje' : 'Proyectos',
      note: 'Notas de tus proyectos',
      draft: 'Borradores de Studio',
    };
    const empties = {
      task: study
        ? 'Aún no has creado pendientes propios de Estudios.'
        : 'Tus pendientes de Studio aparecerán aquí.',
      project: study
        ? 'Agrupa tus próximos pasos alrededor de algo que quieras aprender.'
        : 'Empieza por un proyecto que quieras sacar adelante.',
      note: 'Abre un proyecto de Studio para guardar sus notas.',
      draft: 'Los borradores asociados a tus proyectos y pendientes aparecerán aquí.',
    };
    try {
      if (r.view === 'schedule') {
        root.append(
          E(
            'section',
            { class: 'workspace-empty' },
            E('h2', {}, 'Aún no hay un horario académico conectado'),
            p('Puedes planear tus pendientes en Agenda mientras se acredita la fuente.'),
            link('Abrir Agenda', '#/agenda', 'secondary'),
          ),
        );
      } else if (!r.view) {
        const [tasks, projects] = await Promise.all([read('task', 6), read('project', 6)]);
        if (!current()) return;
        const summary = (entity, page) => {
          const project = entity === 'project',
            all = study && project ? '#/projects?area=studies' : href(r.area, entityViews[entity]);
          const section = list(
            titles[entity],
            page,
            empties[entity],
            create(project ? 'Crear proyecto' : 'Crear pendiente', entityViews[entity]),
            study && !project,
          );
          if (page.total > page.items.length)
            section.append(
              action(project ? 'Ver todos los proyectos' : 'Ver todos los pendientes', all),
            );
          return section;
        };
        if (study)
          root.append(
            E(
              'div',
              { class: 'study-overview' },
              summary('task', tasks),
              summary('project', projects),
            ),
          );
        else root.append(summary('project', projects), summary('task', tasks));
      } else if (r.view === 'calendar') {
        const page = await read('task', 40, { calendarMonth: r.month });
        if (!current()) return;
        root.append(studyAgenda(r, page));
      } else {
        const entity = { tasks: 'task', projects: 'project', notes: 'note', drafts: 'draft' }[
          r.view
        ];
        const page = await read(entity, 40);
        if (!current()) return;
        const tools =
          entity === 'task'
            ? create('Crear pendiente', 'tasks')
            : entity === 'project'
              ? create('Crear proyecto', 'projects')
              : action('Ver proyectos', '#/studio/projects');
        root.append(list(titles[entity], page, empties[entity], tools, study && entity === 'task'));
        const nav = pager(page, r);
        if (nav) root.append(nav);
        if (entity === 'task')
          root.append(action('Ver todos los pendientes de ' + name, '#/tasks?area=' + r.area));
      }
    } catch (error) {
      if (!current()) return;
      const stale = error.code === 'stale_cursor' && r.cursor;
      root.append(
        E(
          'section',
          { class: 'workspace-empty', role: 'alert' },
          E('h2', {}, stale ? 'La lista cambió' : 'No se pudo consultar esta área'),
          p(
            stale
              ? 'Hay cambios guardados desde que abriste esta página.'
              : 'Esto no significa que esté vacía.',
          ),
          stale
            ? link(
                'Volver al inicio de la lista',
                href(r.area, r.view, r.view === 'calendar' ? r.month : ''),
                'secondary',
              )
            : action('Abrir Organizar', '#/tasks?area=' + r.area),
        ),
      );
    } finally {
      loading.remove();
    }
    if (focusTitle && current()) content.querySelector('#main-title')?.focus();
  }
  return {
    handles: () => Boolean(route().valid),
    render,
    permissions(next) {
      active = true;
      grants = [...next];
    },
    leave() {
      serial++;
    },
    reset() {
      active = false;
      serial++;
      grants = [];
    },
  };
}
