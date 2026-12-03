import { careerChart } from './section-charts.mjs';
import { snapshotForm, markFormSaved } from './form-continuity.mjs';
import { loadingInline } from './ui-helpers.mjs';
import {
  UUID,
  WORKSPACE_SCHEMA,
  workspaceRead,
  validateRecord,
  validatePage,
  recordHref,
  dateLabel,
  taskStatuses,
} from './workspace-domain.mjs';

export const careerTracks = Object.freeze({
  internship_2027: 'Prácticas 2027',
  remote_work: 'Trabajo remoto mientras tanto',
  unspecified: 'Por definir',
});
export const targetStages = Object.freeze({
  exploring: 'Por explorar',
  preparing: 'En preparación',
  paused: 'En pausa',
});
const applicationStatuses = {
  sent: 'Enviada',
  ack: 'Recibida',
  oa: 'Evaluación',
  interview: 'Entrevista',
  offer: 'Oferta',
  rejected: 'Rechazada',
  ghosted: 'Sin respuesta',
  withdrawn: 'Retirada',
};
const object = (value) => value && typeof value === 'object' && !Array.isArray(value);

export function validateTargetResult(value, action) {
  if (
    !object(value) ||
    !['ok', 'duplicate'].includes(value.outcome) ||
    ![200, 201].includes(value.status)
  )
    throw Error('target_result');
  const record = validateRecord(value.record, 'target'),
    receipt = value.receipt;
  if (
    !object(receipt) ||
    receipt.id !== action.idempotency_key ||
    receipt.entity !== 'target' ||
    receipt.entityId !== record.id ||
    receipt.version !== record.version ||
    receipt.savedAt !== record.updatedAt ||
    receipt.operation !== action.type
  )
    throw Error('target_receipt');
  if (action.type === 'create_target') {
    if (
      record.version !== 1 ||
      !['company', 'interestLocation', 'track', 'explorationStage'].every(
        (key) => record[key] === action[key],
      ) ||
      record.provenance.kind !== action.provenance.kind ||
      record.provenance.reference !== action.provenance.reference
    )
      throw Error('target_result');
  } else {
    if (record.id !== action.targetId || record.version !== action.expectedVersion + 1)
      throw Error('target_result');
    if (
      action.type === 'update_target' &&
      !Object.entries(action.changes).every(([key, v]) => record[key] === v)
    )
      throw Error('target_result');
    if (action.type === 'set_target_archived' && record.archived !== action.archived)
      throw Error('target_result');
  }
  if (['create_target', 'set_target_next_action'].includes(action.type)) {
    const task = validateRecord(value.nextTask, 'task');
    if (
      task.id !== record.nextActionTaskId ||
      receipt.nextTaskId !== task.id ||
      task.version !== 1 ||
      task.status !== 'pending' ||
      task.area !== 'personal' ||
      task.archived ||
      !['title', 'description', 'dueDate', 'plannedDate', 'priority'].every(
        (key) => task[key] === action.nextAction[key],
      ) ||
      task.projectId !== null ||
      task.goalId !== null ||
      task.parentId !== null
    )
      throw Error('target_task');
  } else if (value.nextTask !== null || receipt.nextTaskId !== null) throw Error('target_task');
  return record;
}

export async function readCareerApplications(api) {
  const response = await api('/api/career/applications'),
    value = await response.json();
  if (
    !response.ok ||
    value.schema !== 'grove-career-owned-applications/v1' ||
    !['available', 'unavailable', 'not_connected', 'not_permitted'].includes(value.status) ||
    !Array.isArray(value.applications) ||
    value.applications.length > 20 ||
    value.readOnly !== true ||
    typeof value.truncated !== 'boolean' ||
    typeof value.sourceID !== 'string' ||
    !value.sourceID ||
    typeof value.instanceID !== 'string' ||
    !value.instanceID
  )
    throw Error('career_source');
  if (value.status !== 'available' && value.applications.length) throw Error('career_source');
  const ids = new Set();
  for (const row of value.applications) {
    if (
      !object(row) ||
      !UUID.test(row.id) ||
      ids.has(row.id) ||
      !Number.isSafeInteger(row.version) ||
      row.version < 1 ||
      !Object.hasOwn(applicationStatuses, row.status) ||
      !object(row.opportunity) ||
      typeof row.opportunity.company !== 'string' ||
      typeof row.opportunity.title !== 'string' ||
      !(row.next_action === null || typeof row.next_action === 'string')
    )
      throw Error('career_record');
    ids.add(row.id);
  }
  return value;
}

export function createCareer({ content, api, epoch, session, el, title, p, link, announce }) {
  const E = (tag, attrs, ...nodes) =>
    el(tag, attrs, ...nodes.filter((v) => v !== null && v !== undefined && v !== false));
  let active = false,
    grants = [],
    serial = 0,
    pending = null,
    saving = false,
    receipt = null;
  const canWrite = () => active && grants.includes('personal:write');
  const button = (text, fn, cls = 'secondary') => {
    const b = E('button', { type: 'button', class: cls }, text);
    b.addEventListener('click', fn);
    return b;
  };
  const route = () => {
    const [path, query = ''] = location.hash.slice(1).split('?'),
      parts = path.split('/').filter(Boolean),
      params = new URLSearchParams(query);
    return { path, parts, params, id: UUID.test(parts[2] ?? '') ? parts[2] : null };
  };
  const handles = () => {
    const { parts, id } = route();
    return (
      parts[0] === 'career' &&
      (parts.length === 1 ||
        (parts.length === 2 && ['targets', 'applications'].includes(parts[1])) ||
        (parts[1] === 'targets' &&
          ((parts[2] === 'new' && parts.length === 3) ||
            (id && (parts.length === 3 || (parts.length === 4 && parts[3] === 'edit'))))) ||
        (parts[1] === 'applications' && id && parts.length === 3))
    );
  };
  const focus = (want) => {
    if (want) content.querySelector('#main-title')?.focus();
  };
  const nav = () =>
    E(
      'nav',
      { class: 'workspace-nav', 'aria-label': 'Career' },
      link('Objetivos', '#/career', route().parts[1] !== 'applications' ? 'is-current' : ''),
      link(
        'Candidaturas',
        '#/career/applications',
        route().parts[1] === 'applications' ? 'is-current' : '',
      ),
    );
  const frame = (heading, description) => {
    const root = E(
      'div',
      { class: 'workspace app-career' },
      nav(),
      E(
        'header',
        { class: 'workspace-heading' },
        E('div', {}, title(heading), p(description, 'workspace-intro')),
      ),
      pendingNotice(),
    );
    content.replaceChildren(root);
    return root;
  };
  function field(label, name, value = '', help = null, type = 'text', required = false, max = 200) {
    const input = E(type === 'textarea' ? 'textarea' : 'input', {
      id: 'target-' + name,
      name,
      ...(type === 'textarea' ? { rows: 3 } : { type }),
      ...(type === 'date' ? { min: '1900-01-01', max: '2200-12-31' } : { maxlength: String(max) }),
      ...(required ? { required: '' } : {}),
    });
    input.value = value ?? '';
    const hint = 'target-' + name + '-help';
    if (help) input.setAttribute('aria-describedby', hint);
    return {
      input,
      node: E(
        'div',
        { class: 'workspace-field' },
        E('label', { for: input.id }, label),
        input,
        help ? E('small', { id: hint }, help) : null,
      ),
    };
  }
  function select(label, name, options, value) {
    const input = E(
      'select',
      { id: 'target-' + name, name },
      ...Object.entries(options).map(([v, text]) => E('option', { value: v }, text)),
    );
    input.value = value;
    return {
      input,
      node: E('div', { class: 'workspace-field' }, E('label', { for: input.id }, label), input),
    };
  }
  function pendingNotice() {
    if (!pending) return null;
    const b = button(saving ? 'Comprobando…' : 'Comprobar guardado', () => void save());
    b.disabled = saving;
    return E(
      'aside',
      { class: 'workspace-pending', role: 'status', 'data-career-pending': '' },
      p(
        saving
          ? 'Guardando el cambio…'
          : 'El guardado aún no está confirmado. Comprueba el mismo intento para evitar duplicarlo.',
      ),
      b,
    );
  }
  function sync() {
    for (const node of content.querySelectorAll('[data-target-write]'))
      node.disabled = !canWrite() || saving || Boolean(pending);
    for (const old of content.querySelectorAll('[data-career-pending]'))
      old.replaceWith(pendingNotice() ?? document.createTextNode(''));
    if (pending && !content.querySelector('[data-career-pending]'))
      content.prepend(pendingNotice());
  }
  function submit(action) {
    if (!canWrite() || pending || saving) {
      announce(
        pending
          ? 'Comprueba primero el guardado pendiente.'
          : 'Esta sesión sólo permite consultar.',
        'error',
      );
      return;
    }
    const form = content.querySelector('form:has([data-target-write])');
    pending = {
      form,
      formSnapshot: snapshotForm(form),
      action: Object.freeze({ ...action, idempotency_key: crypto.randomUUID() }),
      epoch: epoch(),
    };
    void save();
  }
  async function save() {
    if (!active || !pending || saving || pending.epoch !== epoch()) return;
    const attempt = pending;
    saving = true;
    sync();
    try {
      const response = await api('/api/workspace/actions', attempt.action),
        value = await response.json();
      if (!active || attempt !== pending || attempt.epoch !== epoch()) return;
      if (response.ok) {
        const record = validateTargetResult(value, attempt.action);
        markFormSaved(attempt.form, attempt.formSnapshot);
        receipt = value.receipt;
        pending = null;
        announce(
          value.outcome === 'duplicate'
            ? 'Guardado confirmado. El reintento no duplicó el objetivo.'
            : 'Objetivo guardado en este espacio.',
          'ok',
          recordHref('target', record.id),
        );
        saving = false;
        const destination = recordHref('target', record.id);
        if (location.hash === destination) void render({ focusTitle: true });
        else location.hash = destination;
      } else if ([400, 403, 404, 409, 413, 422].includes(response.status)) {
        pending = null;
        const messages = {
          version_conflict:
            'Este objetivo cambió. Tus campos siguen aquí. Relee la ficha antes de intentar otro cambio.',
          next_action_still_open:
            'Termina o archiva el próximo paso actual antes de reemplazarlo o archivar el objetivo.',
        };
        announce(
          messages[value.error] ??
            'No se guardó el cambio. Revisa los campos. Tus datos siguen en el formulario.',
          'error',
        );
        if (value.error === 'version_conflict')
          content.querySelector('.workspace-heading')?.after(
            E(
              'aside',
              { class: 'workspace-scope', role: 'alert' },
              p(messages.version_conflict),
              button('Releer ficha', () => void render({ focusTitle: true })),
            ),
          );
      } else throw Error('target_unconfirmed');
    } catch (error) {
      if (active && attempt.epoch === epoch() && attempt === pending)
        announce('No pudimos confirmar el guardado. Comprueba el mismo intento.', 'error');
    } finally {
      saving = false;
      sync();
    }
  }
  function receiptView(id) {
    return receipt?.entityId === id
      ? E(
          'aside',
          { class: 'workspace-receipt', role: 'status' },
          E('h2', {}, 'Cambio confirmado'),
          p(
            'Versión ' +
              receipt.version +
              ' · ' +
              (receipt.operation === 'create_target'
                ? 'Objetivo y próximo paso guardados juntos'
                : 'Objetivo actualizado'),
          ),
          E('details', {}, E('summary', {}, 'Ver recibo'), E('code', {}, receipt.id)),
        )
      : null;
  }
  async function targetList(root, r) {
    const filters = { archived: r.params.get('filter') === 'archived' };
    const track = r.params.get('track');
    if (Object.hasOwn(careerTracks, track)) filters.track = track;
    const cursor = r.params.get('cursor');
    const value = validatePage(
      await workspaceRead(api, 'read', {
        view: 'targets',
        limit: 40,
        filters,
        ...(cursor ? { cursor } : {}),
      }),
      'target',
    );
    const change = (key, value) => {
      const params = new URLSearchParams(r.params);
      params.delete('cursor');
      if (value) params.set(key, value);
      else params.delete(key);
      location.hash = '#/career' + (params.size ? '?' + params : '');
    };
    const trackField = select(
      'Búsqueda',
      'filter-track',
      { '': 'Todas las búsquedas', ...careerTracks },
      track ?? '',
    );
    trackField.input.addEventListener('change', () => change('track', trackField.input.value));
    const archive = select(
      'Mostrar',
      'filter-archive',
      { '': 'Activos', archived: 'Archivados' },
      r.params.get('filter') ?? '',
    );
    archive.input.addEventListener('change', () => change('filter', archive.input.value));
    const nothing = value.total === 0 && !cursor && !track && !filters.archived;
    root.append(
      E(
        'div',
        { class: 'career-toolbar' },
        nothing ? null : E('div', { class: 'workspace-filters' }, trackField.node, archive.node),
        canWrite() ? link('Nuevo objetivo', '#/career/targets/new', 'primary') : null,
      ),
    );
    root.append(
      value.items.length
        ? E(
            'ul',
            { class: 'workspace-rows' },
            ...value.items.map((record) =>
              E(
                'li',
                { 'data-workspace-record': record.id, 'data-version': record.version },
                link(record.company, recordHref('target', record.id), 'workspace-row-title'),
                p(
                  [
                    record.interestLocation
                      ? 'Ubicación de interés: ' + record.interestLocation
                      : null,
                    careerTracks[record.track],
                    targetStages[record.explorationStage],
                  ]
                    .filter(Boolean)
                    .join(' · '),
                  'workspace-meta',
                ),
              ),
            ),
          )
        : E(
            'section',
            { class: 'workspace-empty' },
            E(
              'h2',
              {},
              filters.archived ? 'No hay objetivos archivados' : '¿Qué empresa quieres explorar?',
            ),
            p('Guarda una empresa y un próximo paso.'),
          ),
    );
    if (value.total > value.items.length || cursor)
      root.append(
        p(
          'Mostrando ' + value.items.length + ' de ' + value.total + ' objetivos.',
          'workspace-page-count',
        ),
      );
    if (value.nextCursor) {
      const params = new URLSearchParams(r.params);
      params.set('cursor', value.nextCursor);
      root.append(link('Siguiente página', '#/career?' + params, 'secondary'));
    }
  }
  function targetForm(root, record = null) {
    const company = field(
        'Empresa',
        'company',
        record?.company,
        'El nombre que quieres investigar.',
        'text',
        true,
        180,
      ),
      locationField = field(
        'Ubicación de interés (opcional)',
        'location',
        record?.interestLocation,
        'Es tu preferencia; no confirma que exista una oficina o vacante.',
        'text',
        false,
        180,
      ),
      track = select('Tipo de búsqueda', 'track', careerTracks, record?.track ?? 'unspecified'),
      stage = select('Etapa', 'stage', targetStages, record?.explorationStage ?? 'exploring');
    const form = E(
      'form',
      { class: 'workspace-form', 'aria-label': record ? 'Editar objetivo' : 'Crear objetivo' },
      company.node,
      locationField.node,
      track.node,
      stage.node,
    );
    let next, due, planned, description, priority;
    if (!record) {
      next = field(
        'Próximo paso',
        'next',
        'Revisar vacantes y requisitos',
        'Una acción concreta; no significa que ya postulaste.',
        'text',
        true,
      );
      description = field(
        'Contexto del próximo paso (opcional)',
        'description',
        '',
        '',
        'textarea',
        false,
        2000,
      );
      due = field(
        'Vence el (opcional)',
        'due',
        null,
        'Sólo si existe una fecha límite real.',
        'date',
      );
      planned = field(
        'Día para trabajarlo (opcional)',
        'planned',
        null,
        'Planearlo no cambia su vencimiento.',
        'date',
      );
      priority = select(
        'Prioridad',
        'priority',
        { low: 'Baja', normal: 'Normal', high: 'Alta' },
        'normal',
      );
      form.append(
        next.node,
        description.node,
        E('div', { class: 'workspace-form-pair' }, planned.node, due.node),
        priority.node,
      );
    }
    const saveButton = E(
      'button',
      { type: 'submit', class: 'primary', 'data-target-write': '' },
      record ? 'Guardar cambios' : 'Guardar objetivo y próximo paso',
    );
    form.append(
      E(
        'div',
        { class: 'actions' },
        saveButton,
        link('Cancelar', record ? recordHref('target', record.id) : '#/career', 'secondary'),
      ),
    );
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      if (!form.reportValidity()) return;
      const values = {
        company: company.input.value.trim(),
        interestLocation: locationField.input.value.trim() || null,
        track: track.input.value,
        explorationStage: stage.input.value,
      };
      if (record)
        submit({
          type: 'update_target',
          targetId: record.id,
          expectedVersion: record.version,
          changes: values,
        });
      else
        submit({
          type: 'create_target',
          ...values,
          provenance: {
            kind: session().realm === 'examples' ? 'example' : 'user_input',
            reference: null,
          },
          nextAction: {
            title: next.input.value.trim(),
            description: description.input.value.trim(),
            plannedDate: planned.input.value || null,
            dueDate: due.input.value || null,
            priority: priority.input.value,
          },
        });
    });
    root.append(form);
    sync();
  }
  async function targetDetail(root, id, edit) {
    const value = await workspaceRead(api, 'get', { entity: 'target', id }),
      record = validateRecord(value.record, 'target'),
      task = validateRecord(value.nextActionTask, 'task');
    if (task.id !== record.nextActionTaskId) throw Error('target_task');
    root.append(E('h2', {}, edit ? 'Editar ' + record.company : record.company));
    root.append(link('Volver a objetivos', '#/career', 'workspace-text-link'));
    if (edit) {
      if (!canWrite()) {
        root.append(p('Esta sesión sólo permite consultar.'));
        return;
      }
      targetForm(root, record);
      return;
    }
    root.append(
      E(
        'dl',
        { class: 'workspace-facts' },
        ...Object.entries({
          Etapa: targetStages[record.explorationStage],
          Búsqueda: careerTracks[record.track],
          'Ubicación de interés': record.interestLocation ?? 'Sin definir',
          Vacante: 'Por identificar',
          Candidatura: 'No registrada a partir de este objetivo',
        }).flatMap(([k, v]) => [E('dt', {}, k), E('dd', {}, v)]),
      ),
      E(
        'section',
        {
          class: 'app-section',
          'data-workspace-record': task.id,
          'data-version': String(task.version),
        },
        E('h2', {}, 'Tu próximo paso'),
        link(task.title, recordHref('task', task.id), 'workspace-focal-title'),
        p(
          taskStatuses[task.status] +
            (task.plannedDate ? ' · Planeada ' + dateLabel(task.plannedDate) : '') +
            (task.dueDate ? ' · Vence ' + dateLabel(task.dueDate) : ''),
          'workspace-meta',
        ),
        p('Este mismo pendiente aparece en Organizar y, cuando tenga fecha, en Agenda.'),
        link('Abrir pendiente', recordHref('task', task.id), 'workspace-text-link'),
      ),
      E(
        'section',
        { class: 'app-section' },
        E('h2', {}, 'De objetivo a candidatura'),
        p(
          'Primero identifica una vacante concreta y revisa sus requisitos. Registra una candidatura cuando hayas postulado; explorar una empresa conserva aquí su propia etapa.',
        ),
      ),
    );
    if (canWrite()) {
      root.append(
        E(
          'div',
          { class: 'actions' },
          link('Editar objetivo', recordHref('target', id) + '/edit', 'secondary'),
          button(record.archived ? 'Recuperar objetivo' : 'Archivar objetivo', () =>
            submit({
              type: 'set_target_archived',
              targetId: id,
              expectedVersion: record.version,
              archived: !record.archived,
            }),
          ),
        ),
      );
      if (!record.archived && (task.status === 'completed' || task.archived)) {
        const next = field(
          'Nuevo próximo paso',
          'replacement',
          '',
          'La tarea anterior se conserva en tu historial.',
          'text',
          true,
        );
        const form = E(
          'form',
          { class: 'workspace-form', 'aria-label': 'Definir siguiente paso' },
          next.node,
          E(
            'button',
            { type: 'submit', class: 'primary', 'data-target-write': '' },
            'Guardar siguiente paso',
          ),
        );
        form.addEventListener('submit', (event) => {
          event.preventDefault();
          if (form.reportValidity())
            submit({
              type: 'set_target_next_action',
              targetId: id,
              expectedVersion: record.version,
              expectedNextActionVersion: task.version,
              nextAction: {
                title: next.input.value.trim(),
                description: '',
                dueDate: null,
                plannedDate: null,
                priority: 'normal',
              },
            });
        });
        root.append(form);
      }
    }
    const saved = receiptView(id);
    if (saved) root.append(saved);
    sync();
  }
  async function applications(root, id) {
    const value = await readCareerApplications(api);
    root.append(p('Solo lectura', 'workspace-origin'));
    if (!id && value.status === 'available' && value.applications.length)
      root.append(careerChart(value, document.documentElement.dataset.realm));
    if (value.status !== 'available') {
      root.append(
        E(
          'section',
          { class: 'workspace-empty' },
          E('h2', {}, 'La fuente no está disponible'),
          p('No pudimos consultar las candidaturas. Esto no significa que no existan.'),
          button('Volver a comprobar', () => void render({ focusTitle: true })),
        ),
      );
      return;
    }
    if (id) {
      const row = value.applications.find((x) => x.id === id);
      if (!row) {
        root.append(
          p(
            value.truncated
              ? 'La candidatura no está en este corte de hasta 20 registros.'
              : 'Esta candidatura no aparece en la consulta actual.',
          ),
          link('Volver a candidaturas', '#/career/applications'),
        );
        return;
      }
      root.append(E('h2', {}, row.opportunity.title || 'Puesto sin registrar'));
      root.append(
        link('Volver a candidaturas', '#/career/applications'),
        E(
          'dl',
          { class: 'workspace-facts' },
          ...Object.entries({
            Empresa: row.opportunity.company,
            Estado: applicationStatuses[row.status],
            Ciudad: row.opportunity.city || 'Sin registrar',
            País: row.opportunity.country || 'Sin registrar',
            'Enviada el': row.applied_at ? dateLabel(row.applied_at.slice(0, 10)) : 'Sin registrar',
          }).flatMap(([k, v]) => [E('dt', {}, k), E('dd', {}, v)]),
        ),
        E(
          'section',
          { class: 'app-section' },
          E('h2', {}, 'Próximo paso registrado'),
          p(row.next_action || 'Todavía no hay un próximo paso en la fuente.'),
          row.next_followup_at
            ? p('Seguimiento: ' + dateLabel(row.next_followup_at.slice(0, 10)))
            : null,
        ),
      );
      return;
    }
    root.append(
      value.applications.length
        ? E(
            'ul',
            { class: 'workspace-rows' },
            ...value.applications.map((row) =>
              E(
                'li',
                { 'data-career-application': row.id, 'data-version': row.version },
                link(
                  row.opportunity.title || 'Puesto sin registrar',
                  '#/career/applications/' + row.id,
                  'workspace-row-title',
                ),
                p(
                  row.opportunity.company + ' · ' + applicationStatuses[row.status],
                  'workspace-meta',
                ),
                row.next_action ? p(row.next_action) : null,
              ),
            ),
          )
        : E(
            'section',
            { class: 'workspace-empty' },
            E('h2', {}, 'La fuente no tiene candidaturas registradas'),
            p('Tus objetivos por explorar siguen en su propia lista.'),
            link('Ver objetivos', '#/career', 'workspace-text-link'),
          ),
    );
    if (value.truncated)
      root.append(
        p(
          'Este corte contiene hasta 20 candidaturas. Puede haber más registros en la fuente.',
          'workspace-page-count',
        ),
      );
  }
  async function render({ focusTitle = false } = {}) {
    const r = route(),
      at = epoch(),
      request = ++serial,
      hash = location.hash;
    if (!active) return;
    const root = frame(
      r.parts[1] === 'applications'
        ? 'Candidaturas'
        : r.parts[2] === 'new'
          ? 'Nuevo objetivo'
          : 'Career',
      null,
    );
    root.append(loadingInline(E, 'Consultando…'));
    try {
      const detached = E('div', {});
      if (r.parts[1] === 'applications') await applications(detached, r.id);
      else if (r.parts[2] === 'new') targetForm(detached);
      else if (r.id) await targetDetail(detached, r.id, r.parts[3] === 'edit');
      else await targetList(detached, r);
      if (!active || request !== serial || at !== epoch() || hash !== location.hash) return;
      root.querySelector('.app-loading')?.remove();
      root.append(...detached.childNodes);
      focus(focusTitle);
      sync();
    } catch (error) {
      if (active && request === serial && at === epoch() && hash === location.hash) {
        root.querySelector('.app-loading')?.remove();
        if (
          error.code === 'stale_cursor' &&
          r.params.has('cursor') &&
          !r.id &&
          r.parts[1] !== 'applications'
        ) {
          const filters = new URLSearchParams(r.params);
          filters.delete('cursor');
          root.append(
            E(
              'section',
              { class: 'workspace-empty', role: 'alert' },
              E('h2', {}, 'La lista cambió'),
              p('Vuelve a la primera página para ver los objetivos con los mismos filtros.'),
              link(
                'Volver al inicio de la lista',
                '#/career' + (filters.size ? '?' + filters : ''),
                'primary',
              ),
            ),
          );
        } else
          root.append(
            E(
              'section',
              { class: 'workspace-empty', role: 'alert' },
              E(
                'h2',
                {},
                error.status === 404
                  ? 'No encontramos ese registro'
                  : 'No se pudo consultar Career',
              ),
              p('Tus registros no cambiaron. Puedes volver a intentarlo.'),
              button('Reintentar', () => void render({ focusTitle: true })),
            ),
          );
        focus(focusTitle);
      }
    }
  }
  return {
    handles,
    render,
    pendingNotice,
    permissions(next) {
      grants = [...next];
      active = true;
    },
    leave() {
      serial++;
    },
    reset() {
      serial++;
      active = false;
      grants = [];
      pending = null;
      receipt = null;
      saving = false;
    },
  };
}
