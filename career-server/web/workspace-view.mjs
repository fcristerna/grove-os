import { snapshotForm, markFormSaved } from './form-continuity.mjs';
import {
  arrangeEditor,
  revealField,
  groupRecords,
  loadingInline,
  loadingState,
  collapseFilters,
} from './ui-helpers.mjs';
import {
  taskStatuses,
  progressStatuses,
  priorityLabels,
  entityLabels,
  entityViews,
  routeNames,
  UUID,
  today,
  weekStart,
  plusDays,
  dateLabel,
  recordHref,
  workspaceRoute,
  routeQuery,
  viewHref,
  filtersFor,
  validateRecord,
  validatePage,
  validateDashboard,
  workspaceRead,
  draftBody,
  decodeDraft,
} from './workspace-domain.mjs';
import { mountWorkspaceHome } from './workspace-home.mjs';
import { createNavigationContext } from './navigation-context.mjs';
import { organizarChart } from './section-charts.mjs';
export { workspaceTaskSummary } from './workspace-home.mjs';
const compact = (...nodes) => nodes.filter((n) => n !== null && n !== undefined && n !== false);
const listNames = {
  task: 'Pendientes',
  project: 'Proyectos',
  goal: 'Objetivos',
  note: 'Notas',
  review: 'Revisiones',
  draft: 'Borradores',
};
export function createWorkspace({ content, api, epoch, el, title, p, link, announce }) {
  const E = (tag, attrs, ...nodes) => el(tag, attrs, ...compact(...nodes));
  let grants = [],
    active = false,
    serial = 0,
    pending = null,
    saving = false,
    receipt = null,
    home = null,
    palette = null,
    paletteReturn = null,
    paletteSerial = 0,
    paletteAbort = null,
    readData = null;
  const uiContext = createNavigationContext({
    epoch,
    focusIds: ['workspace-search', 'workspace-area', 'workspace-priority'],
    classify(hash) {
      const value = workspaceRoute(hash);
      return {
        valid: value.valid,
        key: value.id
          ? 'workspace:' + value.entity + ':' + value.id + (value.edit ? ':edit' : '')
          : 'workspace-view:' + value.path,
        rememberable: !value.id && !value.newRecord,
        acceptsOrigin: Boolean(value.id) || value.newRecord,
        record: Boolean(value.id) && !value.edit,
        promotable: value.newRecord,
        family: value.entity,
        virtualOrigin: value.view === 'search' && !value.id,
      };
    },
  });
  const route = () => workspaceRoute(location.hash),
    handles = () => route().valid;
  const canWrite = () => active && grants.includes('personal:write');
  const canRead = () => active && grants.includes('personal:read');
  const replace = (...nodes) => content.replaceChildren(...compact(...nodes));
  const label = (text, field, help) => {
    if (!field.id) field.id = 'app-field-' + crypto.randomUUID();
    const helpId = field.id + '-help';
    if (help) field.setAttribute('aria-describedby', helpId);
    return E(
      'div',
      { class: 'workspace-field' },
      E('label', { for: field.id }, text),
      field,
      help ? E('small', { id: helpId }, help) : null,
    );
  };
  const anchor = (text, href, cls = '') => link(text, href, cls);
  const button = (text, fn, cls = 'secondary', action = '') => {
    const b = E(
      'button',
      { type: 'button', class: cls, ...(action ? { 'data-workspace-action': action } : {}) },
      text,
    );
    b.addEventListener('click', fn);
    return b;
  };
  const focus = (want) => {
    if (want) content.querySelector('#main-title')?.focus();
    const at = epoch(),
      request = serial,
      hash = location.hash;
    uiContext.watch(
      content,
      () => active && at === epoch() && request === serial && hash === location.hash,
    );
  };

  function navigate(hash, replaceHistory = false) {
    uiContext.rebindOrigin(location.hash, hash);
    if (hash === location.hash) {
      void render({ focusTitle: true });
      return;
    }
    if (replaceHistory) {
      const oldURL = location.href;
      history.replaceState(null, '', hash);
      dispatchEvent(new HashChangeEvent('hashchange', { oldURL, newURL: location.href }));
    } else location.hash = hash;
  }
  function closePalette() {
    paletteAbort?.abort();
    paletteAbort = null;
    if (!palette) return;
    paletteSerial++;
    const old = palette;
    palette = null;
    old.close?.();
    old.remove();
    paletteReturn?.focus();
    paletteReturn = null;
  }
  function permissions(next) {
    uiContext.reset();
    grants = [...next];
    active = true;
  }
  function leave() {
    uiContext.leave(content);
    serial++;
    readData = null;
    home?.dispose();
    home = null;
  }
  function reset() {
    leave();
    uiContext.reset();
    active = false;
    grants = [];
    pending = null;
    saving = false;
    receipt = null;
    closePalette();
  }
  function pendingNotice() {
    if (!pending) return null;
    return E(
      'aside',
      { class: 'workspace-pending', role: 'status' },
      E(
        'p',
        {},
        saving
          ? 'Guardando el cambio en este equipo…'
          : 'Este guardado no está confirmado. Comprueba el mismo intento para evitar duplicarlo.',
      ),
      button(
        saving ? 'Comprobando…' : 'Comprobar guardado',
        () => void save(),
        'secondary',
        'retry',
      ),
    );
  }
  function syncControls() {
    for (const node of content.querySelectorAll('[data-workspace-write]'))
      node.disabled = !canWrite() || saving || Boolean(pending);
    for (const node of content.querySelectorAll('.workspace-pending')) {
      if (!pending) {
        node.remove();
        continue;
      }
      const b = node.querySelector('button');
      if (b) {
        b.disabled = saving;
        b.textContent = saving ? 'Comprobando…' : 'Comprobar guardado';
      }
    }
  }
  function submit(action, after = null) {
    if (!canWrite()) {
      announce('Esta sesión sólo permite consultar.', 'error');
      return;
    }
    if (pending || saving) {
      announce('Primero comprueba el guardado pendiente.', 'error');
      content.querySelector('[data-workspace-action=retry]')?.focus();
      return;
    }
    const form = content.querySelector('form[data-workspace-form]');
    pending = {
      form,
      formSnapshot: snapshotForm(form),
      action: Object.freeze({ ...action, idempotency_key: crypto.randomUUID() }),
      after,
    };
    void save();
  }
  async function save() {
    if (!active || !pending || saving) return;
    const attempt = pending,
      at = epoch(),
      hash = location.hash,
      request = serial;
    saving = true;
    syncControls();
    try {
      const response = await api('/api/workspace/actions', attempt.action),
        value = await response.json();
      if (!active || at !== epoch() || pending !== attempt) return;
      if (response.ok && value.receipt && value.record) {
        const record = validateRecord(value.record);
        markFormSaved(attempt.form, attempt.formSnapshot);
        receipt = value.receipt;
        pending = null;
        if (handles() && location.hash === hash && request === serial) {
          saving = false;
          if (attempt.after) attempt.after(record, value);
          else navigate(recordHref(record.entity, record.id), true);
          announce(
            value.outcome === 'duplicate'
              ? 'Guardado confirmado. El reintento no duplicó el cambio.'
              : value.nextTask
                ? 'Terminada. La siguiente repetición quedó preparada.'
                : 'Guardado en este equipo.',
          );
        }
      } else if ([400, 403, 404, 409, 413, 422].includes(response.status)) {
        pending = null;
        const messages = {
          version_conflict:
            'Hay una versión más reciente. Tus campos siguen aquí. Guarda un borrador antes de releer el registro si quieres conservarlos.',
          open_subtasks:
            'Primero termina o archiva las subtareas abiertas antes de terminar el pendiente principal.',
          active_dependents:
            'Este registro tiene otros registros activos relacionados. Revísalos antes de archivarlo.',
          project_area_mismatch: 'El área del pendiente debe coincidir con el área de su proyecto.',
          archived_reference:
            'La relación elegida está archivada. Recupera ese registro o elige otra relación.',
          review_week_exists:
            'Ya existe una revisión de esa semana. Puedes abrirla desde las revisiones guardadas.',
          recurrence_already_advanced:
            'La siguiente repetición ya está preparada. Revisa el pendiente actual antes de cambiarlo.',
          recurrence_anchor_mismatch:
            'La fecha de referencia debe coincidir con el día planeado o el vencimiento.',
          parent_completed:
            'El pendiente principal ya está terminado. Reábrelo antes de añadir trabajo pendiente.',
          task_archived: 'Recupera el pendiente archivado antes de cambiar su avance.',
          already_completed: 'Este pendiente ya está terminado. No se preparó otra repetición.',
        };
        const message =
          messages[value.error] ??
          'No se guardó el cambio. Revisa los campos y el acceso. Tus campos siguen en el formulario.';
        announce(message, 'error');
        if (location.hash === hash && request === serial) {
          content.querySelector('.workspace-rejected')?.remove();
          const notice = E(
            'aside',
            { class: 'workspace-scope workspace-rejected', role: 'alert' },
            E('p', {}, message),
          );
          if (value.error === 'version_conflict')
            notice.append(button('Releer versión guardada', () => void render(), 'secondary'));
          if (value.error === 'review_week_exists')
            notice.append(anchor('Abrir revisiones guardadas', '#/review', 'workspace-text-link'));
          (content.querySelector('.workspace') ?? content).append(notice);
        }
      } else throw Error('workspace_save_unconfirmed');
    } catch (error) {
      if (active && at === epoch() && error.status !== 401 && pending === attempt) {
        announce('No se pudo confirmar el guardado. Puedes comprobar el mismo intento.', 'error');
        if (location.hash === hash && request === serial) {
          saving = false;
          void render();
        }
      }
    } finally {
      if (active && at === epoch()) {
        saving = false;
        syncControls();
      }
    }
  }
  function nav(r) {
    const tabs = [
      ['tasks', 'Pendientes'],
      ['projects', 'Proyectos'],
      ['objectives', 'Objetivos'],
      ['plan', 'Semana'],
      ['notes', 'Notas'],
      ['review', 'Revisión'],
      ['drafts', 'Borradores'],
    ];
    const links = tabs.map(([path, text]) => {
      const selected = r.path.split('/')[1] === path;
      const link = anchor(text, '#/' + path, selected ? 'is-current' : '');
      if (selected) link.setAttribute('aria-current', 'page');
      return link;
    });
    const drafts = links.pop();
    return E(
      'nav',
      { class: 'workspace-nav organize-nav', 'aria-label': 'Organizar' },
      ...links,
      button('Buscar', () => void openPalette(), 'workspace-nav-search'),
      drafts,
    );
  }
  function frame(r, heading, description, action = null) {
    const navigation = nav(r);
    const root = E(
      'div',
      { class: 'workspace', 'data-workspace-view': r.view },
      navigation,
      E(
        'header',
        { class: 'workspace-heading' },
        E(
          'div',
          {},
          title(heading),
          description ? E('p', { class: 'workspace-intro' }, description) : null,
        ),
        action,
      ),
      pendingNotice(),
    );
    replace(root);
    const selected = navigation.querySelector('a[aria-current=page]');
    if (selected && navigation.scrollWidth > navigation.clientWidth) {
      const right =
        selected.getBoundingClientRect().right - navigation.getBoundingClientRect().right;
      if (right > 0) navigation.scrollLeft = right;
    }
    return root;
  }
  function recordMeta(row) {
    if (row.entity === 'target')
      return (
        ({ exploring: 'Por explorar', preparing: 'En preparación', paused: 'En pausa' }[
          row.explorationStage
        ] ?? '') + (row.interestLocation ? ' · Ubicación de interés: ' + row.interestLocation : '')
      );
    const status =
      taskStatuses[row.status] ??
      progressStatuses[row.status] ??
      { draft: 'Borrador', completed: 'Terminada', active: 'Activa' }[row.status] ??
      '';
    if (row.entity === 'task')
      return [
        row.status !== 'pending' ? status : null,
        row.priority === 'high' ? 'Prioridad alta' : null,
        row.plannedDate ? 'Planeada ' + dateLabel(row.plannedDate) : null,
        row.dueDate ? 'Vence ' + dateLabel(row.dueDate) : null,
      ]
        .filter(Boolean)
        .join(' · ');
    if (row.entity === 'review') return dateLabel(row.weekStart) + ' · ' + status;
    if (row.entity === 'draft') return entityLabels[row.kind] + ' · Borrador';
    return status;
  }
  function rows(items, { context = false } = {}) {
    return E(
      'ul',
      { class: 'workspace-rows ui-record-list' },
      ...items.map((row) =>
        E(
          'li',
          { 'data-workspace-record': row.id, 'data-version': String(row.version) },
          E(
            'div',
            { class: 'ui-row-main' },
            anchor(row.title, recordHref(row.entity, row.id), 'workspace-row-title'),
            row.entity === 'project' || row.entity === 'goal'
              ? E(
                  'p',
                  { class: 'workspace-row-outcome' },
                  row.outcome || 'Aún no definiste el resultado.',
                )
              : null,
          ),
          E(
            'div',
            { class: 'workspace-meta ui-row-meta' },
            context ? E('span', { class: 'ui-kind' }, entityLabels[row.entity]) : null,
            row.area
              ? E(
                  'span',
                  { class: 'ui-row-area', 'data-area': row.area },
                  { personal: 'Personal', studies: 'Estudios', studio: 'Studio' }[row.area],
                )
              : null,
            E('span', {}, recordMeta(row)),
          ),
        ),
      ),
    );
  }
  function taskRows(items) {
    const areas = { personal: 'Personal', studies: 'Estudios', studio: 'Studio' };
    const speaks = (task) => task.archived || task.status !== 'pending';
    const anyState = items.some((task) => speaks(task) || task.priority === 'high');
    const list = E('ul', { class: 'workspace-rows ui-record-list task-register' });
    for (const task of items) {
      const date = (label, value) =>
        value
          ? E(
              'div',
              {},
              E('span', {}, label + ' '),
              E('time', { datetime: value }, dateLabel(value)),
            )
          : null;
      const state = task.archived ? 'Archivada' : taskStatuses[task.status];
      const detail = anchor(task.title, recordHref(task.entity, task.id), 'workspace-row-title');
      detail.append(E('span', { class: 'task-area' }, areas[task.area]));
      list.append(
        E(
          'li',
          { 'data-workspace-record': task.id, 'data-version': String(task.version) },
          E('div', { class: 'ui-row-main' }, detail),
          E(
            'div',
            { class: 'task-state' },
            speaks(task)
              ? E(
                  'span',
                  {
                    class: 'task-state-label',
                    'data-task-state': task.archived ? 'archived' : task.status,
                  },
                  state,
                )
              : null,
            task.priority === 'high'
              ? E('span', { class: 'task-priority' }, 'Prioridad alta')
              : null,
          ),
          E(
            'div',
            { class: 'task-dates' },
            date('Planeada', task.plannedDate),
            date('Vence', task.dueDate),
            !task.plannedDate && !task.dueDate ? E('span', {}, 'Sin fecha') : null,
          ),
        ),
      );
    }
    return E(
      'div',
      { class: 'task-register-region' },
      E(
        'div',
        { class: 'task-register-head', 'aria-hidden': 'true' },
        E('span', {}, 'Pendiente'),
        E('span', {}, anyState ? 'Estado' : ''),
        E('span', {}, 'Fechas'),
      ),
      list,
    );
  }
  function searchGroups(page, r) {
    return E(
      'div',
      { class: 'ui-search-groups' },
      ...groupRecords(page.items).map(([kind, items]) =>
        E(
          'section',
          { 'aria-label': entityLabels[kind] },
          E('h2', { class: 'ui-results-heading' }, entityLabels[kind] + ' · ' + items.length),
          rows(items, { context: false }),
        ),
      ),
    );
  }
  function pagination(page, r) {
    const next = page.nextCursor
      ? anchor('Siguiente página', viewHref(r, { cursor: page.nextCursor }), 'secondary')
      : null;
    const first = r.cursor
      ? anchor('Volver al inicio', viewHref(r, { cursor: '' }), 'workspace-text-link')
      : null;
    return E(
      'nav',
      { class: 'workspace-pagination', 'aria-label': 'Páginas de resultados' },
      page.total > page.items.length || r.cursor
        ? E(
            'p',
            { class: 'workspace-page-count' },
            page.items.length +
              ' de ' +
              page.total +
              ' registros' +
              (r.cursor ? ' · Página siguiente' : ''),
          )
        : null,
      first,
      next,
    );
  }
  function searchTools(r) {
    const field = E('input', {
      id: 'workspace-search',
      name: 'q',
      type: 'search',
      value: r.q,
      maxlength: '100',
      placeholder: r.view === 'search' ? 'Título o contenido' : 'Buscar en esta lista',
      autocomplete: 'off',
    });
    const form = E(
      'form',
      { class: 'workspace-search-form' },
      E('label', { for: field.id, class: 'visually-hidden' }, 'Buscar'),
      field,
      E('button', { type: 'submit', class: 'secondary' }, 'Buscar'),
    );
    form.addEventListener('submit', (e) => {
      e.preventDefault();
      navigate(viewHref(r, { q: field.value.trim(), cursor: '' }));
    });
    return form;
  }
  function filters(r, { bare = false } = {}) {
    const set = (key, v) => navigate(viewHref(r, { [key]: v, cursor: '' }));
    const states = E(
      'nav',
      { class: 'workspace-filters', 'aria-label': 'Filtrar registros' },
      ...Object.entries({
        pending: r.entity === 'task' ? 'Pendientes' : 'Actuales',
        completed: r.entity === 'task' ? 'Terminadas' : 'Completados',
        archived: 'Archivados',
        all: 'Todos',
      })
        .filter(([key]) => !['note', 'draft'].includes(r.entity) || key !== 'completed')
        .map(([value, text]) =>
          anchor(
            text,
            viewHref(r, { filter: value, cursor: '' }),
            r.filter === value ? 'is-current' : '',
          ),
        ),
    );
    const controls = E('div', { class: 'workspace-filter-tools' }, searchTools(r));
    if (bare) return E('div', {}, states);
    if (r.entity === 'task') {
      const area = E(
        'select',
        { id: 'workspace-area' },
        E('option', { value: '' }, 'Todas'),
        E('option', { value: 'personal' }, 'Personal'),
        E('option', { value: 'studies' }, 'Estudios'),
        E('option', { value: 'studio' }, 'Studio'),
      );
      area.value = r.area;
      area.addEventListener('change', () => set('area', area.value));
      const priority = E(
        'select',
        { id: 'workspace-priority' },
        E('option', { value: '' }, 'Todas'),
        ...Object.entries(priorityLabels).map(([v, t]) => E('option', { value: v }, t)),
      );
      priority.value = r.priority;
      priority.addEventListener('change', () => set('priority', priority.value));
      controls.append(
        collapseFilters(E, [label('Área', area), label('Prioridad', priority)], {
          active: (r.area ? 1 : 0) + (r.priority ? 1 : 0),
        }),
      );
    }
    return E(
      'div',
      {},
      states,
      controls,
      r.projectId || r.goalId || r.parentId || r.day
        ? E(
            'p',
            { class: 'workspace-scope' },
            'Vista acotada por una relación o fecha. ',
            anchor(
              'Quitar filtro',
              viewHref(r, { projectId: null, goalId: null, parentId: null, day: null, cursor: '' }),
              'workspace-text-link',
            ),
          )
        : null,
    );
  }
  function drawList(page, r, focusTitle) {
    validatePage(page, r.entity);
    const create =
      canWrite() && r.entity !== 'draft'
        ? anchor(
            r.entity === 'review'
              ? 'Nueva revisión'
              : 'Crear ' + entityLabels[r.entity].toLowerCase(),
            '#/' +
              routeNames[r.entity] +
              '/new' +
              (routeQuery(r, { cursor: '', filter: 'pending' })
                ? '?' + routeQuery(r, { cursor: '', filter: 'pending' })
                : ''),
            'primary',
          )
        : null;
    const root = frame(r, listNames[r.entity], null, create);
    const nothing =
      page.total === 0 &&
      !r.cursor &&
      !r.q &&
      !r.area &&
      !r.priority &&
      !r.day &&
      !r.projectId &&
      !r.goalId &&
      !r.parentId;
    root.append(filters(r, { bare: nothing }));
    if (page.items.length)
      root.append(r.entity === 'task' ? taskRows(page.items) : rows(page.items));
    else
      root.append(
        E(
          'section',
          { class: 'workspace-empty' },
          E(
            'h2',
            {},
            r.q
              ? 'No hay coincidencias.'
              : r.entity === 'draft'
                ? 'No hay borradores guardados.'
                : nothing
                  ? 'Todavía no hay ' + listNames[r.entity].toLowerCase() + '.'
                  : 'No hay registros.',
          ),
          nothing && r.entity !== 'draft'
            ? null
            : E(
                'p',
                {},
                r.q
                  ? 'Prueba otra palabra o cambia los filtros.'
                  : r.entity === 'task'
                    ? 'Crea un pendiente o cambia los filtros.'
                    : r.entity === 'draft'
                      ? 'En un editor, usa Guardar borrador para retomarlo después.'
                      : 'Crea un registro para empezar.',
              ),
        ),
      );
    const empty = root.querySelector('.workspace-empty');
    if (empty) {
      empty.dataset.state = 'empty';
      if (r.q || r.area || r.priority || r.day || r.projectId || r.goalId || r.parentId)
        empty.append(
          anchor(
            'Quitar filtros',
            viewHref(r, {
              q: '',
              area: '',
              priority: '',
              day: null,
              projectId: null,
              goalId: null,
              parentId: null,
              cursor: '',
            }),
            'workspace-text-link',
          ),
        );
      else if (create && !nothing)
        empty.append(
          anchor(create.textContent, create.getAttribute('href'), 'workspace-text-link'),
        );
    }
    root.append(pagination(page, r));
    if (
      r.entity === 'task' &&
      !r.q &&
      !r.area &&
      !r.priority &&
      !r.day &&
      !r.projectId &&
      !r.goalId &&
      !r.parentId &&
      !r.cursor
    ) {
      const heading = root.querySelector('.workspace-heading');
      if (heading && canRead()) void organizarChart(heading, { api, day: today() });
    }
    syncControls();
    focus(focusTitle);
  }
  function field(name, type, value = '', max = 200) {
    return type === 'textarea'
      ? E(
          'textarea',
          {
            id: 'workspace-' + name,
            name,
            rows: name === 'body' ? '10' : '4',
            maxlength: String(max),
          },
          value ?? '',
        )
      : E('input', {
          id: 'workspace-' + name,
          name,
          type,
          value: value ?? '',
          ...(type === 'date'
            ? { min: '1900-01-01', max: '2200-12-31' }
            : { maxlength: String(max), autocomplete: 'off' }),
        });
  }
  function choices(name, options, value) {
    const select = E(
      'select',
      { id: 'workspace-' + name, name },
      ...options.map(([v, t]) => E('option', { value: v }, t)),
    );
    select.value = value ?? '';
    return select;
  }
  function relationship(name, records, value, empty) {
    const options = [['', empty], ...records.map((x) => [x.id, x.title])];
    if (value && !records.some((x) => x.id === value))
      options.push([value, 'Relación elegida previamente']);
    return choices(name, options, value);
  }
  function writeButton(text, action = 'save') {
    return E(
      'button',
      {
        type: 'submit',
        class: 'primary',
        'data-workspace-write': '',
        'data-workspace-action': action,
      },
      text,
    );
  }
  function entityFields(kind, record, r, options, draft = {}) {
    const value = { ...record, ...draft };
    const nodes = [],
      fields = {};
    const add = (name, text, type = 'text', max = 200, help) => {
      fields[name] = field(name, type, value[name], max);
      nodes.push(label(text, fields[name], help));
      return fields[name];
    };
    if (kind !== 'review') {
      const f = add(
        'title',
        kind === 'task'
          ? 'Pendiente'
          : kind === 'project'
            ? 'Nombre del proyecto'
            : kind === 'goal'
              ? 'Qué quieres lograr'
              : 'Título',
      );
      f.required = true;
    }
    if (kind === 'task') {
      add('description', 'Notas', 'textarea', 2000);
      const planned = field('plannedDate', 'date', value.plannedDate ?? r.day),
        due = field('dueDate', 'date', value.dueDate);
      fields.plannedDate = planned;
      fields.dueDate = due;
      nodes.push(
        E(
          'div',
          { class: 'workspace-form-pair' },
          label('Día para trabajarlo', planned),
          label('Vence el', due),
        ),
      );
      fields.area = choices(
        'area',
        [
          ['personal', 'Personal'],
          ['studies', 'Estudios'],
          ['studio', 'Studio'],
        ],
        value.area ??
          options.projects.find((x) => x.id === (value.projectId ?? r.projectId))?.area ??
          r.area ??
          'personal',
      );
      if (!fields.area.value) fields.area.value = 'personal';
      fields.priority = choices(
        'priority',
        Object.entries(priorityLabels),
        value.priority ?? 'normal',
      );
      nodes.push(
        E(
          'div',
          { class: 'workspace-form-pair' },
          label('Área', fields.area),
          label('Prioridad', fields.priority),
        ),
      );
      fields.projectId = relationship(
        'projectId',
        options.projects,
        value.projectId ?? r.projectId,
        'Sin proyecto',
      );
      fields.goalId = relationship(
        'goalId',
        options.goals,
        value.goalId ?? r.goalId,
        'Sin objetivo directo',
      );
      fields.projectId.addEventListener('change', () => {
        const selected = options.projects.find((x) => x.id === fields.projectId.value);
        if (selected) fields.area.value = selected.area;
      });
      nodes.push(
        E(
          'div',
          { class: 'workspace-form-pair' },
          label('Proyecto', fields.projectId),
          label('Objetivo', fields.goalId),
        ),
      );
      if (value.parentId ?? r.parentId)
        nodes.push(
          E(
            'p',
            { class: 'workspace-scope' },
            'Se guardará como subtarea. ',
            anchor('Abrir pendiente principal', recordHref('task', value.parentId ?? r.parentId)),
          ),
        );
      if (!record) {
        const frequency = choices(
          'frequency',
          [
            ['', 'No se repite'],
            ['daily', 'Diaria'],
            ['weekly', 'Semanal'],
            ['monthly', 'Mensual'],
          ],
          value.recurrence?.frequency ?? '',
        );
        const interval = E('input', {
          name: 'interval',
          type: 'number',
          min: '1',
          max: '12',
          step: '1',
          value: String(value.recurrence?.interval ?? 1),
        });
        const anchorDate = field(
          'anchorDate',
          'date',
          value.recurrence?.anchorDate ?? value.plannedDate ?? value.dueDate ?? r.day ?? today(),
        );
        fields.frequency = frequency;
        fields.interval = interval;
        fields.anchorDate = anchorDate;
        frequency.addEventListener('change', () => {
          if (frequency.value) anchorDate.value = planned.value || due.value || anchorDate.value;
        });
        nodes.push(
          E(
            'details',
            { class: 'workspace-optional' },
            E('summary', {}, 'Repetición opcional'),
            label('Frecuencia', frequency),
            E(
              'div',
              { class: 'workspace-form-pair' },
              label('Cada cuántos periodos', interval),
              label(
                'Fecha de referencia',
                anchorDate,
                'Debe coincidir con el día planeado o el vencimiento.',
              ),
            ),
            E(
              'p',
              { class: 'workspace-muted' },
              'La siguiente repetición se prepara sólo cuando la termines y lo elijas.',
            ),
          ),
        );
      }
    }
    if (kind === 'project' || kind === 'goal') {
      add(
        'outcome',
        'Resultado que quieres conseguir',
        'textarea',
        2000,
        'Describe cómo reconocerás que valió la pena.',
      );
      if (kind === 'goal') add('targetDate', 'Fecha objetivo', 'date');
      else {
        fields.area = choices(
          'area',
          [
            ['personal', 'Personal'],
            ['studies', 'Estudios'],
            ['studio', 'Studio'],
          ],
          value.area ?? (r.area || 'personal'),
        );
        fields.goalId = relationship(
          'goalId',
          options.goals,
          value.goalId ?? r.goalId,
          'Sin objetivo',
        );
        nodes.push(
          E(
            'div',
            { class: 'workspace-form-pair' },
            label('Área', fields.area),
            label('Objetivo', fields.goalId),
          ),
        );
      }
      if (record) {
        fields.status = choices('status', Object.entries(progressStatuses), value.status);
        nodes.push(
          label(
            'Estado',
            fields.status,
            'Completar tareas no marca este resultado como logrado automáticamente.',
          ),
        );
      }
    }
    if (kind === 'note') {
      add('body', 'Nota', 'textarea', 8000);
      fields.projectId = relationship(
        'projectId',
        options.projects,
        value.projectId ?? r.projectId,
        'Sin proyecto',
      );
      nodes.push(label('Proyecto', fields.projectId));
    }
    if (kind === 'review') {
      const week = field('weekStart', 'date', record?.weekStart ?? draft.weekStart ?? r.week);
      week.required = true;
      week.readOnly = Boolean(record);
      fields.weekStart = week;
      nodes.push(label('Semana que empieza el lunes', week));
      add('wins', 'Qué avanzó', 'textarea', 4000);
      add('obstacles', 'Qué se interpuso', 'textarea', 4000);
      add('nextSteps', 'Qué harás diferente la próxima semana', 'textarea', 4000);
      if (record) {
        fields.status = choices(
          'status',
          [
            ['draft', 'En preparación'],
            ['completed', 'Revisión cerrada'],
          ],
          value.status,
        );
        nodes.push(label('Estado de la revisión', fields.status));
      }
    }
    const values = () => {
      const result = {};
      for (const [key, node] of Object.entries(fields)) {
        if (['frequency', 'interval', 'anchorDate'].includes(key)) continue;
        result[key] = ['dueDate', 'plannedDate', 'targetDate', 'projectId', 'goalId'].includes(key)
          ? node.value || null
          : node.value.trim();
      }
      if (kind === 'task') {
        if (!record) {
          result.parentId = value.parentId ?? r.parentId ?? null;
          result.recurrence = fields.frequency.value
            ? {
                frequency: fields.frequency.value,
                interval: Number(fields.interval.value),
                anchorDate: fields.anchorDate.value,
              }
            : null;
        }
        if (!result.area) result.area = 'personal';
      }
      return result;
    };
    return { nodes, values };
  }
  async function loadOptions() {
    const [projects, goals] = await Promise.all([
      workspaceRead(api, 'read', { view: 'projects', limit: 100, filters: { archived: false } }),
      workspaceRead(api, 'read', { view: 'goals', limit: 100, filters: { archived: false } }),
    ]);
    validatePage(projects, 'project');
    validatePage(goals, 'goal');
    return {
      projects: projects.items,
      goals: goals.items,
      partial: projects.total > projects.items.length || goals.total > goals.items.length,
    };
  }
  function drawEditor(record, r, options, focusTitle, draft = null) {
    const kind = r.entity;
    const root = frame(
      r,
      (record ? 'Editar ' : kind === 'review' ? 'Nueva ' : 'Crear ') +
        entityLabels[kind].toLowerCase(),
      kind === 'review' ? 'Elige qué continuar, cambiar o terminar.' : null,
    );
    root.classList.add('ui-editor-view');
    root.querySelector('.workspace-nav').remove();
    root.prepend(
      anchor(
        'Volver',
        uiContext.backHref(
          'workspace-view:' + r.path,
          record ? recordHref(kind, record.id) : '#/' + routeNames[kind],
          location.hash,
        ),
        'back',
      ),
    );
    const decoded = draft ? decodeDraft(draft) : {};
    const { nodes, values } = entityFields(kind, record, r, options, decoded);
    const form = E(
      'form',
      { class: 'workspace-editor', 'data-workspace-form': kind },
      ...nodes,
      E(
        'div',
        { class: 'workspace-form-actions' },
        writeButton(
          record
            ? 'Guardar cambios'
            : kind === 'review'
              ? 'Guardar revisión'
              : 'Crear ' + entityLabels[kind].toLowerCase(),
          record ? 'save' : 'create',
        ),
        button(
          'Guardar borrador',
          () => {
            if (!canWrite()) return;
            const fields = values();
            submit(
              {
                type: 'create_draft',
                kind,
                title: fields.title || record?.title || entityLabels[kind] + ' sin terminar',
                body: draftBody(kind, fields),
                targetId: record?.id ?? null,
              },
              (draftRecord) => navigate(recordHref('draft', draftRecord.id), true),
            );
          },
          'secondary',
          'save-draft',
        ),
      ),
    );
    form
      .querySelector('[data-workspace-action=save-draft]')
      .setAttribute('data-workspace-write', '');
    if (options.partial)
      form.prepend(
        E(
          'p',
          { class: 'workspace-scope' },
          'Los selectores muestran los primeros 100 proyectos y objetivos activos. Puedes abrir la lista completa y crear el pendiente desde su proyecto.',
        ),
      );
    if (draft)
      form.prepend(
        E(
          'p',
          { class: 'workspace-scope' },
          'Borrador recuperado. Revísalo y guárdalo como registro cuando estés listo. El borrador se conserva.',
        ),
      );
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      if (!form.reportValidity()) return;
      const fields = values();
      if (
        kind === 'task' &&
        fields.recurrence &&
        ![fields.plannedDate, fields.dueDate].includes(fields.recurrence.anchorDate)
      ) {
        announce(
          'La fecha de referencia debe coincidir con el día planeado o el vencimiento. Elige una de esas fechas.',
          'error',
        );
        revealField(form.elements.anchorDate);
        form.elements.anchorDate.focus();
        return;
      }
      if (
        kind === 'task' &&
        fields.projectId &&
        options.projects.some((x) => x.id === fields.projectId && x.area !== fields.area)
      ) {
        announce('El área debe coincidir con la del proyecto elegido.', 'error');
        revealField(form.elements.area);
        form.elements.area.focus();
        return;
      }
      if (kind === 'review' && weekStart(fields.weekStart) !== fields.weekStart) {
        announce('Elige el lunes de la semana que quieres revisar.', 'error');
        revealField(form.elements.weekStart);
        form.elements.weekStart.focus();
        return;
      }
      if (record) {
        if (kind === 'review') delete fields.weekStart;
        submit({
          type: 'update_' + kind,
          [kind + 'Id']: record.id,
          expectedVersion: record.version,
          changes: fields,
        });
      } else submit({ type: 'create_' + kind, ...fields });
    });
    arrangeEditor(form, kind);
    root.append(form);
    syncControls();
    focus(focusTitle);
  }
  function facts(record) {
    const pairs = [
      [
        'Estado',
        taskStatuses[record.status] ??
          progressStatuses[record.status] ??
          (record.status === 'draft' ? 'En preparación' : 'Activa'),
      ],
    ];
    if (record.entity === 'task')
      pairs.unshift(
        ['Día para trabajarlo', dateLabel(record.plannedDate)],
        ['Vencimiento', dateLabel(record.dueDate)],
        ['Prioridad', priorityLabels[record.priority]],
        ['Área', { personal: 'Personal', studies: 'Estudios', studio: 'Studio' }[record.area]],
      );
    if (record.entity === 'goal') pairs.unshift(['Fecha objetivo', dateLabel(record.targetDate)]);
    return E(
      'dl',
      { class: 'workspace-facts' },
      ...pairs.flatMap(([k, v]) => [E('dt', {}, k), E('dd', {}, v)]),
    );
  }
  function recordActions(record, r) {
    if (!canWrite()) return E('p', { class: 'workspace-muted' }, 'Acceso de consulta.');
    const actions = E(
      'div',
      { class: 'workspace-record-actions' },
      record.entity === 'draft'
        ? null
        : anchor('Editar', recordHref(record.entity, record.id) + '/edit', 'secondary'),
    );
    if (record.entity === 'task' && !record.archived) {
      const status = choices('status', Object.entries(taskStatuses), record.status);
      const form = E(
        'form',
        { class: 'workspace-status-form' },
        label('Avance', status),
        writeButton('Guardar avance'),
      );
      form.querySelector('button').className = 'secondary';
      form.addEventListener('submit', (e) => {
        e.preventDefault();
        submit({
          type: 'set_task_status',
          taskId: record.id,
          expectedVersion: record.version,
          status: status.value,
        });
      });
      actions.append(form);
      if (record.status !== 'completed') {
        const complete = button(
          record.recurrence ? 'Terminar y preparar siguiente' : 'Marcar terminada',
          () =>
            submit({
              type: 'set_task_status',
              taskId: record.id,
              expectedVersion: record.version,
              status: 'completed',
              advanceRecurrence: Boolean(record.recurrence),
            }),
          'primary',
          'complete',
        );
        complete.setAttribute('data-workspace-write', '');
        actions.append(complete);
      }
    }
    const archive = button(
      record.archived ? 'Recuperar registro' : 'Archivar registro',
      () =>
        submit({
          type: 'set_' + record.entity + '_archived',
          [record.entity + 'Id']: record.id,
          expectedVersion: record.version,
          archived: !record.archived,
        }),
      'workspace-text-button',
      'archive',
    );
    archive.setAttribute('data-workspace-write', '');
    actions.append(archive);
    return actions;
  }
  function activityProgress(page, kind, id) {
    const count = page.counts?.completed;
    const completed =
      Number.isSafeInteger(count) && count >= 0 && count <= page.total
        ? count
        : page.items.length === page.total
          ? page.items.filter((x) => x.status === 'completed').length
          : null;
    const labelId = 'workspace-progress-' + id;
    return E(
      'section',
      { class: 'workspace-activity', 'aria-labelledby': labelId },
      E('h2', { id: labelId }, 'Avance del trabajo asociado'),
      E(
        'p',
        {},
        page.total === 0
          ? 'Todavía no hay ' + kind + ' asociados.'
          : completed === null
            ? page.total + ' ' + kind + ' asociados. Abre la lista para revisar sus estados.'
            : completed + ' de ' + page.total + ' ' + kind + ' completados.',
      ),
      page.total && completed !== null
        ? E('progress', {
            value: String(completed),
            max: String(page.total),
            'aria-labelledby': labelId,
          })
        : null,
    );
  }
  function linked(titleText, page, href, emptyText) {
    return E(
      'section',
      { class: 'workspace-related' },
      E(
        'div',
        { class: 'workspace-section-head' },
        E('h2', {}, titleText),
        anchor('Ver todos', href, 'workspace-text-link'),
      ),
      page.items.length ? rows(page.items) : E('p', { class: 'workspace-muted' }, emptyText),
      page.total > page.items.length
        ? E(
            'p',
            { class: 'workspace-page-count' },
            'Vista previa: ' + page.items.length + ' de ' + page.total + '.',
          )
        : null,
    );
  }
  function drawDetail(record, r, related, focusTitle) {
    const root = frame(r, record.title, null);
    root.dataset.workspaceRecord = record.id;
    root.dataset.version = String(record.version);
    const fallback =
      '#/' +
      routeNames[record.entity] +
      (routeQuery(r, { cursor: '', draft: null })
        ? '?' + routeQuery(r, { cursor: '', draft: null })
        : '');
    const back = uiContext.backHref('workspace:' + record.entity + ':' + record.id, fallback);
    root.prepend(
      anchor(
        back.startsWith('#/search')
          ? 'Volver a resultados'
          : back.startsWith('#/plan')
            ? 'Volver a la semana'
            : 'Volver a ' + listNames[record.entity].toLowerCase(),
        back,
        'back',
      ),
    );
    if (record.archived)
      root.append(
        E(
          'p',
          { class: 'workspace-scope' },
          'Este registro está archivado. Puedes recuperarlo sin duplicarlo.',
        ),
      );
    const body = E('section', { class: 'workspace-record-body' });
    if (record.entity === 'task')
      body.append(
        E('p', { class: 'workspace-record-text' }, record.description || 'Sin notas por ahora.'),
      );
    if (['project', 'goal'].includes(record.entity))
      body.append(
        E('h2', {}, 'El resultado'),
        E(
          'p',
          { class: 'workspace-outcome' },
          record.outcome || 'Aún no hay un resultado definido.',
        ),
      );
    if (record.entity === 'note')
      body.append(
        E('div', { class: 'workspace-note-body' }, record.body || 'Esta nota todavía está vacía.'),
      );
    if (record.entity === 'review')
      body.append(
        E('p', { class: 'workspace-meta' }, 'Semana del ' + dateLabel(record.weekStart)),
        ...[
          ['wins', 'Qué avanzó'],
          ['obstacles', 'Qué se interpuso'],
          ['nextSteps', 'Qué sigue'],
        ].map(([key, text]) =>
          E(
            'section',
            { class: 'workspace-reflection' },
            E('h2', {}, text),
            E('p', {}, record[key] || 'Sin registrar.'),
          ),
        ),
      );
    if (record.entity === 'draft') {
      body.append(
        E(
          'p',
          {},
          'Este borrador todavía no es un ' +
            entityLabels[record.kind].toLowerCase() +
            '. Puedes recuperarlo para revisar sus campos.',
        ),
      );
      try {
        const fields = decodeDraft(record);
        body.append(
          E(
            'dl',
            { class: 'workspace-draft-preview' },
            ...Object.entries(fields)
              .filter(([, v]) => typeof v === 'string' && v)
              .map(([k, v]) =>
                E(
                  'div',
                  {},
                  E(
                    'dt',
                    {},
                    {
                      title: 'Título',
                      description: 'Contexto',
                      outcome: 'Resultado',
                      body: 'Nota',
                      wins: 'Avances',
                      obstacles: 'Obstáculos',
                      nextSteps: 'Siguientes pasos',
                      plannedDate: 'Día para trabajarlo',
                      dueDate: 'Vencimiento',
                    }[k] ?? k,
                  ),
                  E('dd', {}, v),
                ),
              ),
          ),
        );
        if (canWrite()) {
          const restore = button(
            'Recuperar borrador',
            () =>
              navigate(
                '#/' +
                  routeNames[record.kind] +
                  '/' +
                  (record.targetId ? record.targetId + '/edit' : 'new') +
                  '?draft=' +
                  record.id,
              ),
            'primary',
            'restore-draft',
          );
          body.append(restore);
        }
      } catch {
        body.append(
          E(
            'p',
            { class: 'workspace-scope' },
            'El formato de este borrador no se reconoce. Su contenido se conserva; no se convertirá automáticamente.',
          ),
        );
      }
    }
    body.append(facts(record), recordActions(record, r));
    root.append(body);
    if (record.entity === 'task') {
      const rel = E('nav', {
        class: 'workspace-relations',
        'aria-label': 'Relaciones del pendiente',
      });
      if (record.projectId)
        rel.append(
          anchor('Abrir proyecto', recordHref('project', record.projectId), 'workspace-text-link'),
        );
      if (record.goalId)
        rel.append(
          anchor('Abrir objetivo', recordHref('goal', record.goalId), 'workspace-text-link'),
        );
      if (record.parentId)
        rel.append(
          anchor(
            'Abrir pendiente principal',
            recordHref('task', record.parentId),
            'workspace-text-link',
          ),
        );
      root.append(rel);
      if (record.recurrence)
        root.append(
          E(
            'p',
            { class: 'workspace-scope' },
            'Repetición ' +
              ({ daily: 'diaria', weekly: 'semanal', monthly: 'mensual' }[
                record.recurrence.frequency
              ] ?? 'definida') +
              '. La siguiente se prepara al terminar con la acción correspondiente.',
          ),
        );
      if (related.tasks) root.append(activityProgress(related.tasks, 'pasos', record.id));
      if (related.tasks)
        root.append(
          ...compact(
            linked(
              'Subtareas',
              related.tasks,
              '#/tasks?parentId=' + record.id,
              'Divide este pendiente en pasos concretos.',
            ),
            canWrite()
              ? anchor(
                  'Añadir subtarea',
                  '#/tasks/new?parentId=' +
                    record.id +
                    (record.projectId ? '&projectId=' + record.projectId : ''),
                  'workspace-text-link',
                )
              : null,
          ),
        );
    }
    if (record.entity === 'project') {
      root.dataset.area = record.area;
      if (record.goalId)
        root.append(
          anchor('Abrir objetivo', recordHref('goal', record.goalId), 'workspace-text-link'),
        );
      if (related.tasks) root.append(activityProgress(related.tasks, 'pendientes', record.id));
      if (related.tasks)
        root.append(
          ...compact(
            linked(
              'Pendientes del proyecto',
              related.tasks,
              '#/tasks?projectId=' + record.id,
              'Todavía no hay pendientes relacionados.',
            ),
            canWrite()
              ? anchor(
                  'Crear pendiente aquí',
                  '#/tasks/new?projectId=' + record.id,
                  'workspace-text-link',
                )
              : null,
          ),
        );
      if (related.notes)
        root.append(
          ...compact(
            linked(
              'Notas de proyecto',
              related.notes,
              '#/notes?projectId=' + record.id,
              'Guarda el contexto que quieras recuperar.',
            ),
            canWrite()
              ? anchor('Añadir nota', '#/notes/new?projectId=' + record.id, 'workspace-text-link')
              : null,
          ),
        );
    }
    if (record.entity === 'goal' && related.projects)
      root.append(activityProgress(related.projects, 'proyectos', record.id));
    if (record.entity === 'goal' && related.projects)
      root.append(
        ...compact(
          linked(
            'Proyectos que lo acercan',
            related.projects,
            '#/projects?goalId=' + record.id,
            'Conecta un proyecto con este resultado.',
          ),
          canWrite()
            ? anchor(
                'Crear proyecto para este objetivo',
                '#/projects/new?goalId=' + record.id,
                'workspace-text-link',
              )
            : null,
        ),
      );
    if (record.entity === 'note' && record.projectId)
      root.append(
        anchor('Abrir proyecto', recordHref('project', record.projectId), 'workspace-text-link'),
      );
    if (receipt)
      root.append(
        E(
          'details',
          { class: 'workspace-receipt' },
          E('summary', {}, 'Recibo del último guardado'),
          E('p', {}, 'El identificador se conserva al comprobar el mismo intento.'),
          E('code', {}, JSON.stringify(receipt)),
        ),
      );
    syncControls();
    focus(focusTitle);
  }
  async function relatedFor(record) {
    const jobs = {};
    if (['task', 'project'].includes(record.entity))
      jobs.tasks = {
        view: 'tasks',
        limit: 30,
        filters: {
          archived: false,
          [record.entity === 'task' ? 'parentId' : 'projectId']: record.id,
        },
      };
    if (record.entity === 'project')
      jobs.notes = { view: 'notes', limit: 10, filters: { archived: false, projectId: record.id } };
    if (record.entity === 'goal')
      jobs.projects = {
        view: 'projects',
        limit: 30,
        filters: { archived: false, goalId: record.id },
      };
    const out = {};
    await Promise.all(
      Object.entries(jobs).map(async ([key, params]) => {
        out[key] = validatePage(await workspaceRead(api, 'read', params));
      }),
    );
    return out;
  }
  function drawPlan(page, unplanned, r, focusTitle) {
    validatePage(page, 'task');
    validatePage(unplanned, 'task');
    const end = plusDays(r.week, 6),
      root = frame(
        r,
        'Semana',
        null,
        canWrite() ? anchor('Crear pendiente', '#/tasks/new?day=' + today(), 'primary') : null,
      );
    const week = field('week', 'date', r.week);
    const form = E(
      'form',
      { class: 'workspace-week-controls' },
      anchor('Semana anterior', '#/plan?week=' + plusDays(r.week, -7), 'secondary'),
      label('Semana del lunes', week),
      E('button', { type: 'submit', class: 'secondary' }, 'Abrir semana'),
      anchor('Semana siguiente', '#/plan?week=' + plusDays(r.week, 7), 'secondary'),
    );
    form.addEventListener('submit', (e) => {
      e.preventDefault();
      if (form.reportValidity()) navigate('#/plan?week=' + weekStart(week.value));
    });
    root.append(
      form,
      E('p', { class: 'workspace-muted' }, dateLabel(r.week) + ' a ' + dateLabel(end)),
    );
    root.append(
      E(
        'div',
        { class: 'workspace-week-grid workspace-plan-grid' },
        ...Array.from({ length: 7 }, (_, i) => {
          const day = plusDays(r.week, i),
            items = page.items.filter((t) => t.plannedDate === day);
          return E(
            'section',
            {
              class: 'workspace-day',
              'data-today': String(day === today()),
              'aria-label': dateLabel(day, { weekday: 'long' }),
            },
            E('h2', {}, E('time', { datetime: day }, dateLabel(day, { weekday: 'short' }))),
            items.length
              ? E(
                  'ul',
                  {},
                  ...items.map((t) =>
                    E(
                      'li',
                      { 'data-workspace-record': t.id, 'data-version': String(t.version) },
                      anchor(t.title, recordHref('task', t.id)),
                      t.status !== 'pending' ? E('small', {}, taskStatuses[t.status]) : null,
                      t.dueDate ? E('small', {}, 'Vence ' + dateLabel(t.dueDate)) : null,
                      canWrite() && t.status !== 'completed' ? planControl(t, r, true) : null,
                    ),
                  ),
                )
              : E(
                  'p',
                  { class: 'workspace-day-empty' },
                  page.total > page.items.length ? 'Sin planes en esta página' : 'Sin planes',
                ),
            page.total > page.items.length
              ? anchor(
                  'Ver pendientes del día',
                  '#/tasks?filter=all&day=' + day,
                  'workspace-text-link',
                )
              : null,
            canWrite() ? anchor('Añadir', '#/tasks/new?day=' + day, 'workspace-day-add') : null,
          );
        }),
      ),
      pagination(page, r),
    );
    const inbox = E(
      'section',
      { class: 'workspace-planning-inbox' },
      E(
        'div',
        { class: 'workspace-section-head' },
        E('h2', {}, 'Sin día planeado'),
        anchor('Abrir todos', '#/tasks', 'workspace-text-link'),
      ),
      unplanned.items.length
        ? E(
            'ul',
            { class: 'workspace-plan-inbox-rows' },
            ...unplanned.items.map((t) =>
              E(
                'li',
                { 'data-workspace-record': t.id, 'data-version': String(t.version) },
                E(
                  'div',
                  {},
                  anchor(t.title, recordHref('task', t.id)),
                  E(
                    'span',
                    { class: 'workspace-meta' },
                    t.dueDate ? 'Vence ' + dateLabel(t.dueDate) : 'Sin vencimiento',
                  ),
                ),
                canWrite() ? planControl(t, r) : null,
              ),
            ),
          )
        : E('p', { class: 'workspace-muted' }, 'No hay pendientes sin plan en esta vista.'),
    );
    if (unplanned.total > unplanned.items.length)
      inbox.append(
        E(
          'p',
          { class: 'workspace-page-count' },
          'Mostrando ' +
            unplanned.items.length +
            ' de ' +
            unplanned.total +
            '. Abre pendientes para recorrerlos.',
        ),
      );
    root.append(inbox);
    syncControls();
    focus(focusTitle);
  }
  function planControl(task, r, folded = false) {
    const date = field('plannedDate', 'date', task.plannedDate ?? '');
    date.id = 'workspace-plan-' + task.id;
    date.setAttribute('aria-label', 'Día para trabajar en ' + task.title);
    const form = E('form', { class: 'workspace-plan-control' }, date, writeButton('Planear'));
    form.querySelector('button').className = 'secondary';
    form.addEventListener('submit', (e) => {
      e.preventDefault();
      if (!form.reportValidity()) return;
      submit(
        {
          type: 'update_task',
          taskId: task.id,
          expectedVersion: task.version,
          changes: { plannedDate: date.value || null },
        },
        () => void render(),
      );
    });
    return folded
      ? E('details', { class: 'ui-plan-change' }, E('summary', {}, 'Cambiar día'), form)
      : form;
  }
  function drawSearch(page, r, focusTitle) {
    validatePage(page);
    const root = frame(r, 'Buscar', null);
    const entity = choices(
      'entity',
      [['', 'Todos los tipos'], ...Object.entries(entityLabels)],
      r.searchEntity,
    );
    entity.addEventListener('change', () =>
      navigate(viewHref(r, { searchEntity: entity.value, cursor: '' })),
    );
    root.append(
      ...compact(
        E(
          'div',
          { class: 'workspace-filter-tools' },
          searchTools(r),
          label('Tipo de registro', entity),
        ),
        r.q
          ? page.items.length
            ? searchGroups(page, r)
            : E(
                'div',
                { class: 'workspace-empty' },
                E('h2', {}, 'No hay coincidencias.'),
                E('p', {}, 'Prueba una palabra del título o del contenido.'),
              )
          : E(
              'p',
              { class: 'workspace-muted' },
              'Escribe algo para buscar en todos tus registros locales.',
            ),
        r.q ? pagination(page, r) : null,
      ),
    );
    syncControls();
    focus(focusTitle);
  }
  async function render({ focusTitle = false } = {}) {
    uiContext.begin(content);
    home?.dispose();
    home = null;
    const request = ++serial,
      at = epoch(),
      hash = location.hash,
      r = route();
    if (!active) return;
    if (!canRead()) {
      replace(
        title('Organización no disponible'),
        p('Esta sesión no permite consultar tu espacio local.'),
      );
      return;
    }
    if (!r.valid) {
      replace(title('Página no encontrada'), anchor('Abrir pendientes', '#/tasks'));
      return;
    }
    if ((r.newRecord || r.edit) && !canWrite()) {
      const root = frame(
        r,
        'Acceso de consulta',
        'Esta sesión permite leer los registros guardados.',
      );
      root.append(anchor('Volver a la lista', '#/' + routeNames[r.entity]));
      focus(focusTitle);
      return;
    }
    replace(
      loadingState({
        el: E,
        title,
        heading:
          r.view === 'search'
            ? 'Busca en tu espacio'
            : r.view === 'plan'
              ? 'Tu semana'
              : (listNames[r.entity] ?? 'Tu espacio'),
        message: 'Consultando lo guardado en este equipo…',
      }),
    );
    const current = () => active && at === epoch() && request === serial && hash === location.hash;
    try {
      if (r.view === 'plan') {
        const [page, unplanned] = await Promise.all([
          workspaceRead(api, 'read', {
            view: 'tasks',
            limit: 100,
            cursor: r.cursor || null,
            filters: { archived: false, plannedFrom: r.week, plannedTo: plusDays(r.week, 6) },
          }),
          workspaceRead(api, 'read', {
            view: 'tasks',
            limit: 30,
            filters: { archived: false, status: 'open', plannedDate: null },
          }),
        ]);
        if (current()) drawPlan(page, unplanned, r, focusTitle);
        return;
      }
      if (r.view === 'search') {
        const page = r.q
          ? await workspaceRead(api, 'search', {
              q: r.q,
              limit: 40,
              cursor: r.cursor || null,
              filters: { archived: false, ...(r.searchEntity ? { entity: r.searchEntity } : {}) },
            })
          : { items: [], total: 0, limit: 40, nextCursor: null };
        if (current()) drawSearch(page, r, focusTitle);
        return;
      }
      if (r.newRecord || r.edit) {
        if (r.newRecord && r.entity === 'review') {
          const existing = validatePage(
            await workspaceRead(api, 'read', {
              view: 'reviews',
              limit: 1,
              filters: { weekStart: r.week },
            }),
            'review',
          );
          if (!current()) return;
          if (existing.items.length) {
            announce('Ya hay una revisión guardada para esa semana.');
            navigate(recordHref('review', existing.items[0].id), true);
            return;
          }
        }
        const jobs = [
          loadOptions(),
          r.id ? workspaceRead(api, 'get', { entity: r.entity, id: r.id }) : Promise.resolve(null),
          r.draft
            ? workspaceRead(api, 'get', { entity: 'draft', id: r.draft })
            : Promise.resolve(null),
        ];
        const [options, value, draftValue] = await Promise.all(jobs);
        if (!current()) return;
        const record = value ? validateRecord(value.record, r.entity) : null;
        const draft = draftValue ? validateRecord(draftValue.record, 'draft') : null;
        if (draft && (draft.kind !== r.entity || draft.targetId !== (r.id ?? null)))
          throw Error('workspace_draft_target');
        drawEditor(record, r, options, focusTitle, draft);
        return;
      }
      if (r.id) {
        const value = await workspaceRead(api, 'get', { entity: r.entity, id: r.id });
        const record = validateRecord(value.record, r.entity);
        const related = await relatedFor(record);
        if (current()) drawDetail(record, r, related, focusTitle);
        return;
      }
      const page = await workspaceRead(api, 'read', {
        view: r.view,
        limit: 40,
        cursor: r.cursor || null,
        filters: filtersFor(r),
      });
      if (current()) {
        readData = page;
        drawList(page, r, focusTitle);
      }
    } catch (error) {
      if (!current() || error.status === 401) return;
      if (error.code === 'stale_cursor') {
        const root = frame(
          r,
          'La lista cambió',
          'Hay cambios guardados desde que abriste esta página. Vuelve al inicio para recorrer los registros actuales.',
        );
        const reload = anchor(
          'Volver al inicio de la lista',
          viewHref(r, { cursor: '' }),
          'primary',
        );
        reload.dataset.workspaceAction = 'reload-list';
        root.append(reload);
        focus(focusTitle);
        return;
      }
      const root = frame(
        r,
        error.status === 404
          ? 'Registro no disponible'
          : 'No se pudo cargar ' +
              (r.id ? 'este registro' : (listNames[r.entity] ?? 'esta vista').toLowerCase()),
        error.status === 404
          ? 'Este registro no existe aquí. No se buscará en fuentes externas.'
          : 'La consulta falló. Tus registros no cambiaron.',
      );
      root.dataset.viewState = 'error';
      root.append(
        button('Reintentar', () => void render({ focusTitle: true }), 'primary'),
        anchor('Volver a pendientes', '#/tasks', 'workspace-text-link'),
      );
      syncControls();
      focus(focusTitle);
    }
  }
  async function renderHome({ mount = content, focusTitle = false, refresh = null } = {}) {
    const refreshHome =
      typeof refresh === 'function' ? refresh : () => void renderHome({ mount, focusTitle: true });
    home?.dispose();
    home = null;
    const request = ++serial,
      at = epoch(),
      hash = location.hash;
    if (!canRead()) {
      mount.replaceChildren(
        title('Tu espacio'),
        p('Esta sesión no permite consultar tu organización local.'),
      );
      return null;
    }
    mount.replaceChildren(
      title('Tu espacio'),
      p('Consultando lo guardado en este equipo…', 'workspace-intro'),
    );
    try {
      const day = today(),
        start = weekStart(day);
      const [value, weekValue] = await Promise.all([
        workspaceRead(api, 'read', { view: 'dashboard', today: day }),
        workspaceRead(api, 'read', {
          view: 'tasks',
          limit: 100,
          filters: { archived: false, plannedFrom: start, plannedTo: plusDays(start, 6) },
        }),
      ]);
      if (!active || at !== epoch() || request !== serial || hash !== location.hash) return null;
      validateDashboard(value);
      home = mountWorkspaceHome({
        value,
        weekValue,
        mount,
        el: E,
        canWrite: canWrite(),
        onCapture: () => navigate('#/tasks/new'),
        onRefresh: refreshHome,
        focusTitle,
      });
      const notice = pendingNotice();
      if (notice) home.root.prepend(notice);
      syncControls();
      return home;
    } catch (error) {
      if (
        !active ||
        at !== epoch() ||
        request !== serial ||
        hash !== location.hash ||
        error.status === 401
      )
        return null;
      mount.replaceChildren(
        E(
          'div',
          { class: 'workspace' },
          title('Tu espacio no está disponible'),
          p(
            'No pudimos consultar lo guardado en este equipo. No se sustituyó por ejemplos.',
            'workspace-intro',
          ),
          button('Reintentar consulta', refreshHome, 'secondary'),
        ),
      );
      return null;
    }
  }
  async function openPalette() {
    if (!canRead() || palette) return;
    paletteReturn = document.activeElement;
    const input = E('input', {
      name: 'q',
      type: 'search',
      placeholder: 'Busca pendientes, proyectos o notas',
      autocomplete: 'off',
      maxlength: '100',
      'aria-label': 'Buscar en tu espacio',
    });
    const results = E('div', {
      class: 'workspace-command-results',
      'aria-live': 'polite',
      'aria-busy': 'false',
    });
    const dialog = E(
      'dialog',
      {
        id: 'workspace-command',
        class: 'workspace-command',
        'aria-labelledby': 'workspace-command-title',
      },
      E(
        'div',
        { class: 'workspace-command-head' },
        E('h2', { id: 'workspace-command-title' }, 'Buscar'),
        button('Cerrar', closePalette, 'workspace-text-button'),
      ),
      E('p', { class: 'ui-search-scope' }, 'Pendientes, proyectos, objetivos y notas.'),
      input,
      results,
      E(
        'p',
        { class: 'workspace-command-help' },
        'Flechas o Tab para recorrer · Enter para abrir · Escape para cerrar',
      ),
    );
    palette = dialog;
    document.body.append(dialog);
    const links = () => [...results.querySelectorAll('a')];
    dialog.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        closePalette();
        return;
      }
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        const items = links(),
          index = items.indexOf(document.activeElement);
        if (!items.length) return;
        if (document.activeElement === input || index >= 0) {
          event.preventDefault();
          const next = event.key === 'ArrowDown' ? index + 1 : index - 1;
          if (next < 0) {
            input.focus();
          } else items[Math.min(next, items.length - 1)].focus();
        }
      } else if (event.key === 'Enter' && document.activeElement === input && input.value.trim()) {
        const first = results.querySelector('a[data-ui-result]');
        if (first) {
          event.preventDefault();
          first.click();
        }
      }
    });
    dialog.addEventListener('cancel', (event) => {
      event.preventDefault();
      closePalette();
    });
    dialog.addEventListener('click', (event) => {
      if (event.target === dialog) closePalette();
    });
    const shortcut = (text, href, origin = null) => {
      const a = anchor(text, href);
      a.addEventListener('click', (event) => {
        const plain =
          !event.defaultPrevented &&
          event.button === 0 &&
          !event.metaKey &&
          !event.ctrlKey &&
          !event.shiftKey &&
          !event.altKey;
        const remembered = Boolean(
          origin && plain && uiContext.rememberVirtualOrigin(origin, href),
        );
        closePalette();
        if (remembered && href === location.hash) {
          event.preventDefault();
          navigate(href);
        }
      });
      return a;
    };
    const defaults = () => {
      results.dataset.state = 'ready';
      results.setAttribute('aria-busy', 'false');
      results.replaceChildren(
        E('h3', { class: 'ui-results-heading' }, 'Accesos rápidos'),
        E(
          'nav',
          { 'aria-label': 'Accesos rápidos' },
          ...compact(
            canWrite() ? shortcut('Capturar pendiente', '#/tasks/new') : null,
            shortcut('Planificar la semana', '#/plan'),
            shortcut('Abrir proyectos', '#/projects'),
            shortcut('Abrir objetivos', '#/objectives'),
            shortcut('Revisar la semana', '#/review'),
            shortcut('Recuperar borradores', '#/drafts'),
          ),
        ),
      );
    };
    async function runSearch() {
      const query = input.value.trim(),
        request = ++paletteSerial,
        at = epoch();
      paletteAbort?.abort();
      paletteAbort = null;
      if (query) paletteAbort = new AbortController();
      const ownAbort = paletteAbort;
      if (!query) {
        defaults();
        return;
      }
      results.dataset.state = 'loading';
      results.setAttribute('aria-busy', 'true');
      results.replaceChildren(loadingInline(E, 'Buscando en este espacio…'));
      try {
        const page = validatePage(
          await workspaceRead(
            api,
            'search',
            { q: query, limit: 8, filters: { archived: false } },
            { signal: ownAbort?.signal },
          ),
        );
        if (palette !== dialog || at !== epoch() || request !== paletteSerial) return;
        results.dataset.state = page.items.length ? 'ready' : 'empty';
        results.setAttribute('aria-busy', 'false');
        const groups = groupRecords(page.items).map(([kind, items]) =>
          E(
            'section',
            { class: 'ui-command-group', 'aria-label': entityLabels[kind] },
            E('h3', { class: 'ui-results-heading' }, entityLabels[kind]),
            E(
              'ul',
              {},
              ...items.map((row) => {
                const a = shortcut(
                  row.title,
                  recordHref(row.entity, row.id),
                  '#/search?' + new URLSearchParams({ q: query }),
                );
                a.dataset.r09Result = row.id;
                return E(
                  'li',
                  {},
                  a,
                  E(
                    'span',
                    { class: 'workspace-meta' },
                    row.area
                      ? { personal: 'Personal', studies: 'Estudios', studio: 'Studio' }[row.area]
                      : recordMeta(row) || entityLabels[kind],
                  ),
                );
              }),
            ),
          ),
        );
        results.replaceChildren(
          ...(page.items.length
            ? groups
            : [
                E(
                  'p',
                  { class: 'ui-search-empty' },
                  'No hay coincidencias. Prueba otra palabra o abre la búsqueda completa.',
                ),
              ]),
          E(
            'p',
            { class: 'ui-result-count' },
            page.items.length + ' de ' + page.total + ' resultados',
          ),
          shortcut('Ver todos los resultados', '#/search?q=' + encodeURIComponent(query)),
        );
      } catch (error) {
        if (error.name === 'AbortError') return;
        if (
          palette === dialog &&
          at === epoch() &&
          request === paletteSerial &&
          error.status !== 401
        ) {
          results.dataset.state = 'error';
          results.setAttribute('aria-busy', 'false');
          results.replaceChildren(
            E(
              'p',
              { class: 'ui-search-error' },
              'La búsqueda no está disponible. No se pudo verificar si hay coincidencias.',
            ),
            button('Reintentar búsqueda', () => void runSearch(), 'secondary'),
          );
        }
      } finally {
        if (paletteAbort === ownAbort) paletteAbort = null;
      }
    }
    input.addEventListener('input', () => void runSearch());
    defaults();
    dialog.showModal();
    input.focus();
  }
  const keydown = (event) => {
    if (
      active &&
      (event.metaKey || event.ctrlKey) &&
      event.key.toLowerCase() === 'k' &&
      !event.altKey
    ) {
      event.preventDefault();
      void openPalette();
    }
  };
  document.addEventListener('keydown', keydown);
  return {
    handles,
    render,
    renderHome,
    permissions,
    leave,
    reset,
    pendingNotice,
    openPalette,
    dispose() {
      reset();
      document.removeEventListener('keydown', keydown);
    },
  };
}
