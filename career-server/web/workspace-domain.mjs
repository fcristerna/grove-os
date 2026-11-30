export const WORKSPACE_SCHEMA = 'grove-local-personal-workspace/v3';
export const UUID = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;
export const taskStatuses = Object.freeze({
  pending: 'Pendiente',
  in_progress: 'En curso',
  completed: 'Terminada',
});
export const progressStatuses = Object.freeze({
  active: 'En curso',
  paused: 'En pausa',
  completed: 'Completado',
});
export const priorityLabels = Object.freeze({ low: 'Baja', normal: 'Normal', high: 'Alta' });
export const entityLabels = Object.freeze({
  task: 'Pendiente',
  project: 'Proyecto',
  goal: 'Objetivo',
  note: 'Nota',
  review: 'Revisión',
  draft: 'Borrador',
  target: 'Objetivo Career',
});
export const entityViews = Object.freeze({
  task: 'tasks',
  project: 'projects',
  goal: 'goals',
  note: 'notes',
  review: 'reviews',
  draft: 'drafts',
  target: 'targets',
});
export const routeNames = Object.freeze({
  task: 'tasks',
  project: 'projects',
  goal: 'objectives',
  note: 'notes',
  review: 'review',
  draft: 'drafts',
  target: 'career/targets',
});
const byRoute = Object.fromEntries(Object.entries(routeNames).map(([k, v]) => [v, k]));
export function civilDate(v) {
  if (
    typeof v !== 'string' ||
    !/^\d{4}-\d{2}-\d{2}$/.test(v) ||
    v < '1900-01-01' ||
    v > '2200-12-31'
  )
    return false;
  const d = new Date(v + 'T12:00:00Z');
  return Number.isFinite(d.getTime()) && d.toISOString().slice(0, 10) === v;
}
export function today() {
  return new Intl.DateTimeFormat('en-CA', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    timeZone: 'America/Mazatlan',
  }).format(new Date());
}
export function plusDays(day, n) {
  if (!civilDate(day)) throw Error('workspace_date');
  const d = new Date(day + 'T12:00:00Z');
  d.setUTCDate(d.getUTCDate() + n);
  const v = d.toISOString().slice(0, 10);
  if (!civilDate(v)) throw Error('workspace_date');
  return v;
}
export function weekStart(day = today()) {
  const d = new Date(day + 'T12:00:00Z');
  return plusDays(day, -((d.getUTCDay() + 6) % 7));
}
export function dateLabel(day, options = {}) {
  return day === null || day === undefined
    ? 'Sin fecha'
    : civilDate(day)
      ? new Intl.DateTimeFormat('es-MX', {
          day: 'numeric',
          month: 'short',
          timeZone: 'UTC',
          ...options,
        }).format(new Date(day + 'T12:00:00Z'))
      : 'Fecha no disponible';
}
export function recordHref(entity, id, query = '') {
  if (!Object.hasOwn(routeNames, entity) || !UUID.test(id)) throw Error('workspace_identity');
  return '#/' + routeNames[entity] + '/' + id + (query ? '?' + query : '');
}
export function workspaceRoute(hash) {
  const [path, raw = ''] = hash.replace(/^#/, '').split('?', 2),
    parts = path.split('/').filter(Boolean),
    params = new URLSearchParams(raw),
    entity = Object.hasOwn(byRoute, parts[0]) ? byRoute[parts[0]] : null;
  const id = UUID.test(parts[1] ?? '') ? parts[1] : null,
    newRecord = parts[1] === 'new',
    edit = parts[2] === 'edit';
  const utility = ['plan', 'search'].includes(parts[0]);
  const valid =
    (entity &&
      parts.length <= 3 &&
      (!parts[1] || id || newRecord) &&
      (!parts[2] || (edit && id))) ||
    (utility && parts.length === 1);
  const filter = ['pending', 'completed', 'archived', 'all'].includes(params.get('filter'))
    ? params.get('filter')
    : 'pending';
  const q = (params.get('q') ?? '').slice(0, 100),
    area = ['personal', 'studies', 'studio'].includes(params.get('area')) ? params.get('area') : '',
    priority = Object.hasOwn(priorityLabels, params.get('priority')) ? params.get('priority') : '';
  const week = civilDate(params.get('week')) ? weekStart(params.get('week')) : weekStart();
  const ids = Object.fromEntries(
    ['projectId', 'goalId', 'parentId', 'draft'].map((k) => [
      k,
      UUID.test(params.get(k) ?? '') ? params.get(k) : null,
    ]),
  );
  const day = civilDate(params.get('day')) ? params.get('day') : null;
  return {
    valid: Boolean(valid && !(entity === 'draft' && (newRecord || edit))),
    path,
    entity,
    view: utility ? parts[0] : entityViews[entity],
    id,
    newRecord,
    edit,
    filter,
    q,
    area,
    priority,
    week,
    day,
    ...ids,
    cursor: (params.get('cursor') ?? '').slice(0, 2000),
    searchEntity: Object.hasOwn(entityLabels, params.get('entity')) ? params.get('entity') : '',
  };
}
export function routeQuery(r, change = {}) {
  const x = { ...r, ...change };
  return new URLSearchParams(
    Object.entries({
      filter: x.filter === 'pending' ? '' : x.filter,
      q: x.q,
      area: x.area,
      priority: x.priority,
      projectId: x.projectId,
      goalId: x.goalId,
      parentId: x.parentId,
      week: x.view === 'plan' ? x.week : '',
      day: x.day,
      cursor: x.cursor,
      entity: x.view === 'search' ? x.searchEntity : '',
      draft: x.draft,
    }).filter(([, v]) => v !== null && v !== undefined && v !== ''),
  ).toString();
}
export function viewHref(r, change = {}) {
  const x = { ...r, ...change },
    path = x.view === 'plan' || x.view === 'search' ? x.view : routeNames[x.entity];
  const q = routeQuery(x);
  return '#/' + path + (q ? '?' + q : '');
}
export function filtersFor(r) {
  const f = { archived: r.filter === 'archived' };
  if (r.q) f.q = r.q;
  if (r.area) f.area = r.area;
  if (r.priority) f.priority = r.priority;
  for (const key of ['projectId', 'goalId', 'parentId']) if (r[key]) f[key] = r[key];
  if (r.entity === 'task' && r.filter !== 'all' && r.filter !== 'archived')
    f.status = r.filter === 'completed' ? 'completed' : 'open';
  if (['project', 'goal'].includes(r.entity) && r.filter === 'completed') f.status = 'completed';
  if (r.entity === 'review' && r.filter === 'completed') f.status = 'completed';
  if (r.day) f.plannedDate = r.day;
  return f;
}
const object = (v) => v && typeof v === 'object' && !Array.isArray(v);
const string = (v, n) => typeof v === 'string' && v.length <= n;
const date = (v) => v === null || civilDate(v);
const ref = (v) => v === null || UUID.test(v);
export function validateRecord(v, expected) {
  if (
    !object(v) ||
    !UUID.test(v.id) ||
    v.source !== 'local-personal' ||
    !Object.hasOwn(entityViews, v.entity) ||
    (expected && v.entity !== expected) ||
    !string(v.title, 200) ||
    !v.title.trim() ||
    typeof v.archived !== 'boolean' ||
    !Number.isSafeInteger(v.version) ||
    v.version < 1 ||
    ![v.createdAt, v.updatedAt].every(
      (x) => typeof x === 'string' && Number.isFinite(Date.parse(x)),
    )
  )
    throw Error('workspace_record');
  if (
    v.entity === 'target' &&
    (!string(v.company, 180) ||
      !v.company.trim() ||
      v.title !== v.company ||
      v.status !== v.explorationStage ||
      !['exploring', 'preparing', 'paused'].includes(v.explorationStage) ||
      !['internship_2027', 'remote_work', 'unspecified'].includes(v.track) ||
      !(
        v.interestLocation === null ||
        (string(v.interestLocation, 180) && v.interestLocation.trim())
      ) ||
      !UUID.test(v.nextActionTaskId) ||
      !object(v.provenance) ||
      !['user_input', 'example'].includes(v.provenance.kind) ||
      !(v.provenance.reference === null || string(v.provenance.reference, 200)))
  )
    throw Error('workspace_target');
  if (
    v.entity === 'task' &&
    (!Object.hasOwn(taskStatuses, v.status) ||
      !string(v.description, 2000) ||
      !date(v.dueDate) ||
      !date(v.plannedDate) ||
      !['personal', 'studies', 'studio'].includes(v.area) ||
      !Object.hasOwn(priorityLabels, v.priority) ||
      ![v.projectId, v.goalId, v.parentId].every(ref))
  )
    throw Error('workspace_task');
  if (
    v.entity === 'project' &&
    (!string(v.outcome, 2000) ||
      !['personal', 'studies', 'studio'].includes(v.area) ||
      !ref(v.goalId) ||
      !Object.hasOwn(progressStatuses, v.status))
  )
    throw Error('workspace_project');
  if (
    v.entity === 'goal' &&
    (!string(v.outcome, 2000) || !date(v.targetDate) || !Object.hasOwn(progressStatuses, v.status))
  )
    throw Error('workspace_goal');
  if (v.entity === 'note' && (!string(v.body, 8000) || !ref(v.projectId)))
    throw Error('workspace_note');
  if (
    v.entity === 'review' &&
    (!civilDate(v.weekStart) ||
      weekStart(v.weekStart) !== v.weekStart ||
      !['wins', 'obstacles', 'nextSteps'].every((k) => string(v[k], 4000)) ||
      !['draft', 'completed'].includes(v.status))
  )
    throw Error('workspace_review');
  if (
    v.entity === 'draft' &&
    (v.kind === 'target' ||
      !Object.hasOwn(entityViews, v.kind) ||
      v.kind === 'draft' ||
      !string(v.body, 12000) ||
      !ref(v.targetId))
  )
    throw Error('workspace_draft');
  return v;
}
export function validatePage(v, expected) {
  if (
    !object(v) ||
    !Array.isArray(v.items) ||
    v.items.length > 100 ||
    !Number.isSafeInteger(v.total) ||
    v.total < v.items.length ||
    !Number.isInteger(v.limit) ||
    v.limit < 1 ||
    v.limit > 100 ||
    !(v.nextCursor === null || typeof v.nextCursor === 'string')
  )
    throw Error('workspace_page');
  if (v.schema !== undefined && v.schema !== WORKSPACE_SCHEMA) throw Error('workspace_schema');
  if (v.source !== undefined && v.source !== 'local-personal') throw Error('workspace_source');
  v.items.forEach((r) => validateRecord(r, expected));
  if (new Set(v.items.map((r) => r.id)).size !== v.items.length) throw Error('workspace_duplicate');
  return v;
}
export function validateDashboard(v) {
  if (
    !object(v) ||
    v.schema !== WORKSPACE_SCHEMA ||
    v.source !== 'local-personal' ||
    !object(v.totals)
  )
    throw Error('workspace_dashboard');
  for (const k of [
    'todayTasks',
    'overdueTasks',
    'upcomingTasks',
    'activeProjects',
    'activeGoals',
    'recentNotes',
    'weekReview',
    'unplannedTasks',
  ])
    validatePage(v[k]);
  return v;
}
export async function workspaceRead(api, method, params, transport = {}) {
  const response = await api('/api/workspace/read', { method, params }, transport);
  const value = await response.json();
  if (!response.ok) {
    const e = Error('workspace_read');
    e.status = response.status;
    e.code = value.error;
    throw e;
  }
  return value;
}
export function draftBody(kind, fields) {
  if (!Object.hasOwn(routeNames, kind) || kind === 'draft' || !object(fields))
    throw Error('workspace_draft');
  return JSON.stringify({ schema: 'grove-workspace-editor/v1', kind, fields });
}
export function decodeDraft(record) {
  validateRecord(record, 'draft');
  let body;
  try {
    body = JSON.parse(record.body);
  } catch {
    throw Error('workspace_draft_format');
  }
  if (
    !object(body) ||
    body.schema !== 'grove-workspace-editor/v1' ||
    body.kind !== record.kind ||
    !object(body.fields) ||
    Object.keys(body.fields).length > 20
  )
    throw Error('workspace_draft_format');
  const allowed = {
    task: [
      'title',
      'description',
      'dueDate',
      'plannedDate',
      'area',
      'priority',
      'projectId',
      'goalId',
      'parentId',
      'recurrence',
    ],
    project: ['title', 'outcome', 'area', 'goalId', 'status'],
    goal: ['title', 'outcome', 'targetDate', 'status'],
    note: ['title', 'body', 'projectId'],
    review: ['weekStart', 'wins', 'obstacles', 'nextSteps', 'status'],
  }[record.kind];
  for (const [key, value] of Object.entries(body.fields)) {
    if (!allowed.includes(key)) throw Error('workspace_draft_fields');
    if (['projectId', 'goalId', 'parentId'].includes(key)) {
      if (!ref(value)) throw Error('workspace_draft_reference');
    } else if (['dueDate', 'plannedDate', 'targetDate'].includes(key)) {
      if (!date(value)) throw Error('workspace_draft_date');
    } else if (key === 'weekStart') {
      if (value !== '' && !civilDate(value)) throw Error('workspace_draft_date');
    } else if (key === 'recurrence') {
      if (
        value !== null &&
        (!object(value) ||
          !['daily', 'weekly', 'monthly'].includes(value.frequency) ||
          !Number.isInteger(value.interval) ||
          value.interval < 1 ||
          value.interval > 12 ||
          !civilDate(value.anchorDate) ||
          Object.keys(value).some((k) => !['frequency', 'interval', 'anchorDate'].includes(k)))
      )
        throw Error('workspace_draft_recurrence');
    } else if (
      !string(
        value,
        key === 'body'
          ? 8000
          : ['wins', 'obstacles', 'nextSteps'].includes(key)
            ? 4000
            : ['description', 'outcome'].includes(key)
              ? 2000
              : 200,
      )
    )
      throw Error('workspace_draft_text');
    if (key === 'area' && !['personal', 'studies', 'studio'].includes(value))
      throw Error('workspace_draft_area');
    if (key === 'priority' && !Object.hasOwn(priorityLabels, value))
      throw Error('workspace_draft_priority');
    if (
      key === 'status' &&
      !(
        record.kind === 'review' ? ['draft', 'completed'] : ['active', 'paused', 'completed']
      ).includes(value)
    )
      throw Error('workspace_draft_status');
  }
  return body.fields;
}
