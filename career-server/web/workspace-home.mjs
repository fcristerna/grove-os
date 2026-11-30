import {
  validateDashboard,
  validatePage,
  taskStatuses,
  priorityLabels,
  today,
  weekStart,
  plusDays,
  dateLabel,
  recordHref,
} from './workspace-domain.mjs';
import { dayColumns, attachTooltip, tableView, freshness } from './charts.mjs';
const compact = (...nodes) => nodes.filter((n) => n !== null && n !== undefined && n !== false);
export function workspaceTaskSummary({
  value,
  el,
  area = '',
  heading = 'Lo que quieres retomar',
  canWrite = false,
}) {
  const E = (tag, attrs, ...nodes) => el(tag, attrs, ...compact(...nodes));
  const root = E('section', { class: 'workspace workspace-summary', 'aria-label': heading });
  root.append(
    E(
      'div',
      { class: 'workspace-section-head' },
      E('h2', {}, heading),
      E(
        'a',
        { href: '#/tasks' + (area ? '?area=' + area : ''), class: 'workspace-text-link' },
        'Ver todos',
      ),
    ),
  );
  if (!value) {
    root.append(
      E(
        'p',
        { class: 'workspace-muted' },
        'La bandeja local no está disponible. No equivale a que esté vacía.',
      ),
    );
    return root;
  }
  validatePage(value, 'task');
  const items = area ? value.items.filter((t) => t.area === area) : value.items;
  root.append(E('p', { class: 'workspace-origin' }, 'Creados aquí · Guardados en este equipo'));
  root.append(
    items.length
      ? E(
          'ul',
          { class: 'workspace-rows' },
          ...items
            .slice(0, 5)
            .map((t) =>
              E(
                'li',
                { 'data-workspace-record': t.id, 'data-version': String(t.version) },
                E(
                  'a',
                  { href: recordHref('task', t.id) },
                  E('strong', {}, t.title),
                  E(
                    'span',
                    { class: 'workspace-meta' },
                    taskStatuses[t.status] +
                      (t.plannedDate ? ' · Planeada ' + dateLabel(t.plannedDate) : '') +
                      (t.dueDate ? ' · Vence ' + dateLabel(t.dueDate) : ''),
                  ),
                ),
              ),
            ),
        )
      : E(
          'p',
          { class: 'workspace-muted' },
          'Lo que captures aquí aparecerá en tu organización personal.',
        ),
  );
  if (value.total > items.length)
    root.append(
      E(
        'p',
        { class: 'workspace-page-count' },
        'Mostrando ' + items.length + ' de ' + value.total + '. Abre la lista para recorrer todos.',
      ),
    );
  if (canWrite)
    root.append(
      E(
        'a',
        { href: '#/tasks/new' + (area ? '?area=' + area : ''), class: 'workspace-text-link' },
        'Crear pendiente',
      ),
    );
  return root;
}
export function mountWorkspaceHome({
  value,
  weekValue = null,
  mount,
  el,
  canWrite = false,
  onCapture = () => {},
  onRefresh = () => {},
  onOpen = () => {},
  focusTitle = false,
  weekInsights = null,
  insightsAt = null,
  pulse = null,
  projectsBlock = null,
  sourcesRow = null,
}) {
  validateDashboard(value);
  if (weekValue) validatePage(weekValue, 'task');
  const E = (tag, attrs, ...nodes) => el(tag, attrs, ...compact(...nodes));
  const day = today(),
    start = weekStart(day),
    end = plusDays(start, 6);
  const a = (text, href, cls = '') => {
    const node = E('a', { href, class: cls }, text);
    node.addEventListener('click', () => onOpen(href));
    return node;
  };
  const button = (text, click, cls = 'secondary') => {
    const node = E('button', { type: 'button', class: cls }, text);
    node.addEventListener('click', click);
    return node;
  };
  const row = (t) =>
    E(
      'li',
      { 'data-workspace-record': t.id, 'data-version': String(t.version) },
      a(t.title, recordHref('task', t.id)),
      E(
        'span',
        { class: 'workspace-meta' },
        taskStatuses[t.status] +
          (t.plannedDate ? ' · Planeada ' + dateLabel(t.plannedDate) : '') +
          (t.dueDate ? ' · Vence ' + dateLabel(t.dueDate) : ''),
      ),
    );
  const partialNext = ['todayTasks', 'overdueTasks', 'unplannedTasks'].some(
    (key) => value[key].total > value[key].items.length,
  );
  const focal =
    value.todayTasks.items.find((t) => t.status !== 'completed') ??
    value.overdueTasks.items.find((t) => t.status !== 'completed') ??
    value.unplannedTasks.items.find((t) => t.status !== 'completed') ??
    null;
  const main = E('div', { class: 'workspace-home-main' });
  const focalContent = focal
    ? E(
        'div',
        { 'data-workspace-record': focal.id, 'data-version': String(focal.version) },
        a(focal.title, recordHref('task', focal.id), 'workspace-focal-title'),
        focal.description
          ? E('p', { class: 'workspace-focal-description' }, focal.description)
          : null,
        E(
          'div',
          { class: 'workspace-tags' },
          E('span', {}, taskStatuses[focal.status]),
          focal.priority === 'high' ? E('span', {}, 'Prioridad alta') : null,
          focal.plannedDate ? E('span', {}, 'Planeada ' + dateLabel(focal.plannedDate)) : null,
          focal.dueDate ? E('span', {}, 'Vence ' + dateLabel(focal.dueDate)) : null,
        ),
        a(
          'Abrir pendiente',
          recordHref('task', focal.id),
          'workspace-text-link workspace-resume ui-open-record',
        ),
      )
    : E(
        'div',
        { class: 'workspace-empty' },
        E('h3', {}, partialNext ? 'Revisa tus próximos pasos' : 'No hay pendientes para retomar'),
        canWrite
          ? button('Crear pendiente', onCapture, 'primary')
          : a('Abrir pendientes', '#/tasks', 'workspace-text-link'),
      );
  main.append(
    E(
      'section',
      { class: 'workspace-now', 'aria-labelledby': 'workspace-now-title' },
      E(
        'div',
        { class: 'workspace-section-head' },
        E('h2', { id: 'workspace-now-title' }, 'Continuar'),
        a('Ver el día', '#/tasks?day=' + day, 'workspace-text-link'),
      ),
      focalContent,
    ),
  );
  const rest = value.todayTasks.items.filter((t) => t.id !== focal?.id).slice(0, 4);
  const todaySection = rest.length
    ? E(
        'section',
        { 'aria-labelledby': 'workspace-today-title', class: 'workspace-today' },
        E(
          'div',
          { class: 'workspace-section-head' },
          E('h2', { id: 'workspace-today-title' }, 'Para hoy'),
          a('Ver todos', '#/tasks?day=' + day, 'workspace-text-link'),
        ),
        E('ul', { class: 'workspace-home-rows' }, ...rest.map(row)),
      )
    : null;
  const context = value.overdueTasks.total
    ? E(
        'aside',
        { class: 'workspace-home-context', 'aria-label': 'Vencimientos' },
        E(
          'section',
          { class: 'workspace-overdue' },
          E('h2', {}, 'Vencimientos por revisar'),
          E(
            'p',
            {},
            value.overdueTasks.total +
              ' ' +
              (value.overdueTasks.total === 1 ? 'pendiente vencido' : 'pendientes vencidos'),
          ),
          E(
            'ul',
            { class: 'workspace-context-list' },
            ...value.overdueTasks.items
              .filter((t) => t.id !== focal?.id)
              .slice(0, 3)
              .map(row),
          ),
          a('Ver pendientes', '#/tasks', 'workspace-text-link'),
        ),
      )
    : null;
  // Today's list and the overdue review share the column beside Continuar.
  if (todaySection || context) {
    main.classList.add('ui-with-today');
    main.append(E('div', { class: 'dash-side' }, todaySection, context));
  }
  const days = Array.from({ length: 7 }, (_, i) => plusDays(start, i));
  const week = E(
    'section',
    { class: 'workspace-week-section home-week', 'aria-labelledby': 'workspace-week-title' },
    E(
      'div',
      { class: 'workspace-section-head home-week-heading' },
      E(
        'div',
        {},
        E('h2', { id: 'workspace-week-title' }, 'Esta semana'),
        E('p', { class: 'workspace-muted' }, dateLabel(start) + ' a ' + dateLabel(end)),
      ),
      a('Planear semana', '#/plan?week=' + start, 'workspace-text-link'),
    ),
  );
  const counts = weekInsights ? Object.fromEntries(weekInsights.map((d) => [d.date, d])) : null,
    peak = weekInsights ? Math.max(0, ...weekInsights.map((d) => Math.max(d.planned, d.due))) : 0;
  const countText = (d) =>
    (d.planned === 1 ? '1 planeado' : d.planned + ' planeados') +
    ' · ' +
    (d.due === 1 ? '1 vence' : d.due + ' vencen');
  if (counts)
    week.append(
      E(
        'ul',
        { class: 'dash-legend dash-week-legend' },
        E('li', {}, E('i', { class: 'dash-key', 'data-series': 'planned' }), 'Planeado'),
        E('li', {}, E('i', { class: 'dash-key', 'data-series': 'due' }), 'Vence'),
        E(
          'li',
          { class: 'dash-scale' },
          peak ? 'El día más cargado tiene ' + peak : 'Sin fechas esta semana',
        ),
      ),
    );
  if (weekValue) {
    const partial = weekValue.total > weekValue.items.length;
    const byDay = days.map((date) => weekValue.items.filter((task) => task.plannedDate === date));
    const tablist = E('div', {
      class: 'home-week-strip',
      role: 'tablist',
      'aria-label': 'Día de la semana',
    });
    const panel = E('div', {
      id: 'home-day-panel',
      class: 'home-day-panel',
      role: 'tabpanel',
      tabindex: '0',
    });
    const tabs = days.map((date, index) => {
      const weekday = new Intl.DateTimeFormat('es-MX', {
        weekday: 'short',
        timeZone: 'UTC',
      }).format(new Date(date + 'T12:00:00Z'));
      const count = byDay[index].length,
        info = counts?.[date];
      const summary = info
        ? countText(info).replace(' · ', ', ')
        : partial
          ? 'corte parcial'
          : count === 0
            ? 'sin pendientes'
            : count === 1
              ? 'un pendiente'
              : count + ' pendientes';
      const tab = E(
        'button',
        {
          type: 'button',
          role: 'tab',
          id: 'home-week-day-' + date,
          'aria-controls': 'home-day-panel',
          'data-today': String(date === day),
          'aria-label': dateLabel(date, { weekday: 'long' }) + ', ' + summary,
        },
        E(
          'span',
          { class: 'home-week-weekday', 'aria-hidden': 'true' },
          date === day ? 'Hoy' : weekday,
        ),
        E(
          'span',
          { class: 'home-week-number', 'aria-hidden': 'true' },
          String(Number(date.slice(-2))),
        ),
        info
          ? dayColumns(info.planned, info.due, peak)
          : E(
              'span',
              { class: 'home-week-marks', 'aria-hidden': 'true' },
              ...Array.from({ length: Math.min(count, 3) }, () => E('i', {})),
            ),
      );
      if (date === day) tab.setAttribute('aria-current', 'date');
      if (info)
        attachTooltip(tab, () => [
          [
            String(info.planned),
            (info.planned === 1 ? 'planeado' : 'planeados') +
              (info.plannedCompleted
                ? ' · ' +
                  info.plannedCompleted +
                  ' ' +
                  (info.plannedCompleted === 1 ? 'terminado' : 'terminados')
                : ''),
            'planned',
          ],
          [
            String(info.due),
            (info.due === 1 ? 'vence' : 'vencen') +
              (info.due
                ? ' · ' + info.dueOpen + ' ' + (info.dueOpen === 1 ? 'abierto' : 'abiertos')
                : ''),
            'due',
          ],
        ]);
      return tab;
    });
    function showDay(index) {
      const date = days[index],
        tasks = byDay[index];
      tabs.forEach((tab, i) => {
        tab.setAttribute('aria-selected', String(i === index));
        tab.tabIndex = i === index ? 0 : -1;
      });
      panel.setAttribute('aria-labelledby', tabs[index].id);
      const list = tasks.length
        ? E('ul', { class: 'workspace-home-rows home-day-items' }, ...tasks.slice(0, 3).map(row))
        : E(
            'p',
            { class: 'workspace-muted home-day-empty' },
            partial
              ? 'Este día puede tener pendientes fuera del corte.'
              : 'Sin pendientes planeados.',
          );
      const more =
        partial || tasks.length > 3
          ? a(
              'Ver pendientes del día',
              '#/tasks?day=' + date + '&filter=all',
              'workspace-text-link',
            )
          : null;
      const add = canWrite
        ? a('Añadir pendiente', '#/tasks/new?day=' + date, 'workspace-text-link')
        : null;
      panel.replaceChildren(
        E(
          'div',
          { class: 'home-day-heading' },
          E(
            'div',
            {},
            E('h3', {}, dateLabel(date, { weekday: 'long', month: 'long' })),
            counts?.[date] ? E('p', { class: 'dash-day-counts' }, countText(counts[date])) : null,
          ),
          add,
        ),
        list,
        ...compact(more),
      );
    }
    tabs.forEach((tab, i) => {
      tab.addEventListener('click', () => showDay(i));
      tab.addEventListener('keydown', (event) => {
        const dest = { ArrowLeft: (i + 6) % 7, ArrowRight: (i + 1) % 7, Home: 0, End: 6 }[
          event.key
        ];
        if (dest === undefined) return;
        event.preventDefault();
        showDay(dest);
        tabs[dest].focus();
      });
      tablist.append(tab);
    });
    week.append(tablist, panel);
    const nextPlanned = days.findIndex((date, index) => date > day && byDay[index].length > 0);
    showDay(rest.length && nextPlanned !== -1 ? nextPlanned : days.indexOf(day));
    if (partial)
      week.append(
        E(
          'p',
          { class: 'workspace-page-count' },
          'Mostrando ' +
            weekValue.items.length +
            ' de ' +
            weekValue.total +
            ' pendientes de la semana.',
        ),
      );
  } else
    week.append(
      E(
        'p',
        { class: 'workspace-muted' },
        'No pudimos cargar la planificación. Vuelve a intentarlo desde la semana.',
      ),
    );
  const review = value.weekReview?.items?.[0] ?? null;
  week.append(
    E(
      'div',
      { class: 'ui-week-review' },
      review?.status === 'completed'
        ? E('span', { class: 'workspace-muted' }, 'Revisión guardada')
        : null,
      a(
        'Revisión semanal',
        review?.id ? recordHref('review', review.id) : '#/review/new?week=' + start,
        'workspace-text-link',
      ),
    ),
  );
  if (counts && weekValue)
    week.append(
      tableView(
        'Pendientes de la semana por día',
        ['Día', 'Planeados', 'Terminados de lo planeado', 'Vencen', 'Vencen y siguen abiertos'],
        weekInsights.map((d) => [
          dateLabel(d.date, { weekday: 'short' }),
          d.planned,
          d.plannedCompleted,
          d.due,
          d.dueOpen,
        ]),
      ),
      freshness('Organizar · este equipo', insightsAt),
    );
  const projects = E(
    'section',
    { class: 'workspace-project-focus', 'aria-labelledby': 'workspace-project-title' },
    E(
      'div',
      { class: 'workspace-section-head' },
      E('h2', { id: 'workspace-project-title' }, 'Proyectos'),
      a('Ver todos', '#/projects', 'workspace-text-link'),
    ),
  );
  projects.append(
    value.activeProjects.items.length
      ? E(
          'ul',
          { class: 'workspace-project-rows' },
          ...value.activeProjects.items
            .slice(0, 3)
            .map((project) =>
              E(
                'li',
                { 'data-workspace-record': project.id, 'data-version': String(project.version) },
                E(
                  'div',
                  {},
                  a(project.title, recordHref('project', project.id)),
                  project.outcome ? E('p', {}, project.outcome) : null,
                ),
                E(
                  'span',
                  { class: 'workspace-meta' },
                  { personal: 'Personal', studies: 'Estudios', studio: 'Studio' }[project.area],
                ),
              ),
            ),
        )
      : E('p', { class: 'workspace-muted' }, 'No hay proyectos activos.'),
  );
  if (canWrite && !value.activeProjects.items.length)
    projects.append(a('Crear proyecto', '#/projects/new', 'workspace-text-link'));
  const search = a('Buscar', '#/search', 'workspace-search-launch');
  search.setAttribute('aria-label', 'Buscar en tu espacio');
  search.append(E('kbd', {}, '⌘ K'));
  const header = E(
    'header',
    { class: 'workspace-home-heading' },
    E(
      'div',
      { class: 'home-dateline' },
      E('h1', { id: 'main-title', tabindex: '-1' }, 'Hoy'),
      E(
        'time',
        { class: 'workspace-date', datetime: day },
        dateLabel(day, { weekday: 'long', month: 'long' }),
      ),
    ),
    E(
      'div',
      { class: 'workspace-home-tools' },
      search,
      button('Actualizar', onRefresh, 'workspace-refresh'),
    ),
  );
  const root = E(
    'div',
    { class: 'workspace workspace-home home-desk', 'data-workspace-view': 'home' },
    header,
    pulse,
    E('div', { class: 'workspace-home-grid' }, main),
    E('div', { class: 'home-planning' }, week, projectsBlock ?? projects),
    sourcesRow,
  );
  mount.replaceChildren(root);
  if (focusTitle) root.querySelector('#main-title')?.focus();
  return {
    dispose() {
      root.remove();
    },
    root,
  };
}
