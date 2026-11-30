import { loadingState } from './ui-helpers.mjs';
import {
  WORKSPACE_SCHEMA,
  workspaceRead,
  validateDashboard,
  validatePage,
  today,
  weekStart,
  plusDays,
  recordHref,
} from './workspace-domain.mjs';
import { mountWorkspaceHome } from './workspace-home.mjs';
import { readCareerApplications, careerTracks } from './career-view.mjs';
import {
  readWorkspaceInsights,
  readFinanceInsights,
  pulseBlock,
  projectsBlock,
  carteraBlock,
  careerBlock,
} from './insights.mjs';
import { hideTooltip } from './charts.mjs';

export function createHome({ content, api, epoch, session, el, title, p, link, announce }) {
  let active = false,
    grants = [],
    serial = 0,
    mounted = null;
  const E = (tag, attrs, ...nodes) =>
    el(tag, attrs, ...nodes.filter((v) => v !== null && v !== undefined && v !== false));
  const button = (text, fn) => {
    const b = E('button', { type: 'button', class: 'secondary' }, text);
    b.addEventListener('click', fn);
    return b;
  };
  const settled = (result, at) => ({
    result:
      result.status === 'fulfilled' ? { status: 'ok', value: result.value } : { status: 'failed' },
    at,
  });
  async function render({ focusTitle = false } = {}) {
    if (!active) return;
    const request = ++serial,
      at = epoch(),
      hash = location.hash,
      day = today(),
      start = weekStart(day);
    content.replaceChildren(
      loadingState({
        el: E,
        title,
        heading: 'Tu espacio',
        message: 'Reuniendo tus próximos pasos…',
      }),
    );
    // Each source is read once, in parallel; one failing never hides the others.
    const results = await Promise.allSettled([
      workspaceRead(api, 'read', { view: 'dashboard', today: day }),
      workspaceRead(api, 'read', {
        view: 'tasks',
        limit: 100,
        filters: { archived: false, plannedFrom: start, plannedTo: plusDays(start, 6) },
      }),
      readCareerApplications(api),
      readWorkspaceInsights(api, day),
      readFinanceInsights(api, day),
    ]);
    const readAt = new Date();
    if (!active || request !== serial || at !== epoch() || hash !== location.hash) return;
    let dashboard = null,
      week = null,
      workspaceError = false;
    try {
      if (results[0].status === 'fulfilled') dashboard = validateDashboard(results[0].value);
      else workspaceError = true;
      if (results[1].status === 'fulfilled') week = validatePage(results[1].value, 'task');
    } catch {
      dashboard = null;
      workspaceError = true;
    }
    const career = settled(results[2], readAt),
      insights = settled(results[3], readAt),
      finance = settled(results[4], readAt);
    let taskContext = new Map(),
      contextKnown = false;
    if (dashboard && week && week.revision !== dashboard.todayTasks.revision) week = null;
    if (dashboard) {
      try {
        const revision = dashboard.todayTasks.revision;
        if (
          !Number.isSafeInteger(revision) ||
          [
            'todayTasks',
            'overdueTasks',
            'upcomingTasks',
            'unplannedTasks',
            'activeProjects',
            'activeGoals',
            'recentNotes',
            'weekReview',
          ].some((key) => dashboard[key].revision !== revision)
        )
          throw Error('home_revision');
        const ids = [
          ...new Set(
            [
              ...dashboard.todayTasks.items,
              ...dashboard.overdueTasks.items,
              ...dashboard.unplannedTasks.items,
            ].map((t) => t.id),
          ),
        ];
        for (let i = 0; i < ids.length; i += 100) {
          const value = await workspaceRead(api, 'read', {
            view: 'target_context',
            taskIds: ids.slice(i, i + 100),
          });
          if (
            value.schema !== WORKSPACE_SCHEMA ||
            value.source !== 'local-personal' ||
            value.view !== 'target_context' ||
            !Array.isArray(value.items) ||
            value.revision !== revision
          )
            throw Error('home_revision');
          for (const row of value.items) {
            if (
              !ids.includes(row.taskId) ||
              taskContext.has(row.taskId) ||
              typeof row.archived !== 'boolean' ||
              !['exploring', 'preparing', 'paused'].includes(row.explorationStage)
            )
              throw Error('home_context');
            taskContext.set(row.taskId, row);
          }
        }
        contextKnown = true;
      } catch {
        contextKnown = false;
      }
    }
    if (!active || request !== serial || at !== epoch() || hash !== location.hash) return;
    mounted?.dispose();
    mounted = null;
    hideTooltip();
    const retry = () => void render({ focusTitle: true });
    const realm = session()?.realm;
    // The week counts come from the same revision as the dashboard, or are not shown.
    const sameRevision =
      insights.result.status === 'ok' &&
      dashboard &&
      insights.result.value.revision === dashboard.todayTasks.revision;
    const pulse = pulseBlock({ ...insights, day, onRetry: retry });
    const projects = projectsBlock({ ...insights, onRetry: retry });
    const sourcesRow = E(
      'div',
      { class: 'dash-sources-row' },
      carteraBlock({ ...finance, day, onRetry: retry }),
      careerBlock({ ...career, realm, onRetry: retry }),
    );
    if (dashboard && contextKnown) {
      const allowed = (task) => {
        const target = taskContext.get(task.id);
        return !target || (!target.archived && target.explorationStage !== 'paused');
      };
      const projected = { ...dashboard };
      for (const key of ['todayTasks', 'overdueTasks', 'unplannedTasks'])
        projected[key] = { ...dashboard[key], items: dashboard[key].items.filter(allowed) };
      mounted = mountWorkspaceHome({
        value: projected,
        weekValue: week,
        mount: content,
        el: E,
        canWrite: grants.includes('personal:write'),
        onCapture: () => {
          location.hash = '#/tasks/new';
        },
        onRefresh: () => void render({ focusTitle: true }),
        focusTitle,
        weekInsights: sameRevision ? insights.result.value.week.days : null,
        insightsAt: readAt,
        pulse,
        projectsBlock: projects,
        sourcesRow,
      });
      const focal = content.querySelector('.workspace-now [data-workspace-record]'),
        context = focal ? taskContext.get(focal.dataset.workspaceRecord) : null;
      if (context)
        focal.prepend(
          E(
            'p',
            { class: 'app-target-context' },
            'Objetivo Career: ',
            link(context.company, recordHref('target', context.targetId)),
            ' · ' + careerTracks[context.track],
          ),
        );
    } else {
      content.replaceChildren(
        E(
          'div',
          { class: 'workspace workspace-home home-desk' },
          E('header', { class: 'workspace-home-heading' }, E('div', {}, title('Hoy'))),
          E(
            'section',
            { class: 'workspace-empty', role: 'alert' },
            E(
              'h2',
              {},
              workspaceError
                ? 'Tu organización no pudo consultarse'
                : 'Los próximos pasos necesitan actualizarse',
            ),
            p(
              workspaceError
                ? 'Esto no significa que tu bandeja esté vacía.'
                : 'Los registros cambiaron durante la consulta. Abre Organizar o vuelve a actualizar.',
            ),
            E(
              'div',
              { class: 'actions' },
              button('Actualizar', () => void render({ focusTitle: true })),
              link('Abrir Organizar', '#/tasks', 'secondary'),
            ),
          ),
          pulse,
          projects,
          sourcesRow,
        ),
      );
    }
    const root = content.querySelector('.workspace-home');
    const sources = E(
      'details',
      {
        class: 'app-source-overview ui-source-disclosure',
        'aria-labelledby': 'app-information-title',
      },
      E('summary', { id: 'app-information-title' }, 'Conexiones'),
      link('Ver información', '#/information', 'workspace-text-link'),
    );
    const sourceRow = (name, state, description, href) =>
      E(
        'li',
        {},
        E('div', {}, href ? link(name, href) : E('strong', {}, name), p(description)),
        E(
          'span',
          { class: 'app-state', 'data-state': state },
          state === 'available'
            ? 'Disponible'
            : state === 'not_connected'
              ? 'Sin conectar'
              : 'No disponible',
        ),
      );
    const careerValue = career.result.status === 'ok' ? career.result.value : null;
    sources.append(
      E(
        'ul',
        { class: 'app-source-list' },
        sourceRow(
          'Organización personal',
          dashboard ? 'available' : 'unavailable',
          dashboard
            ? 'Pendientes, proyectos y notas de este espacio.'
            : 'La consulta falló; no se puede afirmar que esté vacío.',
          '#/tasks',
        ),
        sourceRow(
          'Cartera',
          finance.result.status === 'ok' ? 'available' : 'unavailable',
          finance.result.status === 'ok'
            ? 'Compromisos y pagos registrados en este equipo.'
            : 'La consulta falló; no se puede afirmar que no haya pagos.',
          '#/cartera',
        ),
        sourceRow(
          'Career · candidaturas',
          careerValue?.status === 'available' ? 'available' : 'unavailable',
          careerValue?.status === 'available'
            ? careerValue.applications.length
              ? 'Consulta de hasta 20 registros · Sólo lectura.'
              : 'Fuente consultada: no hay candidaturas en este corte.'
            : 'La fuente no pudo consultarse. Los objetivos siguen separados.',
          '#/career/applications',
        ),
        sourceRow(
          'Estudios · fuente académica',
          'not_connected',
          'Puedes organizar tus pendientes propios de Estudios. La fuente académica sigue sin conectar.',
          '#/studies',
        ),
      ),
    );
    root.append(sources);
    if (focusTitle) content.querySelector('#main-title')?.focus();
  }
  return {
    render,
    permissions(next) {
      active = true;
      grants = [...next];
    },
    leave() {
      serial++;
      hideTooltip();
      mounted?.dispose();
      mounted = null;
    },
    reset() {
      active = false;
      serial++;
      hideTooltip();
      mounted?.dispose();
      mounted = null;
      grants = [];
    },
  };
}
