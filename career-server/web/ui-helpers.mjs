/** Presentation helpers only. No storage, timers, network, or source admission. */
export function loadingInline(el, message = 'Consultando tus registros locales…') {
  return el(
    'div',
    {
      class: 'app-loading ui-loading-body',
      role: 'status',
      'aria-live': 'polite',
      'aria-busy': 'true',
    },
    el('p', { class: 'ui-loading-message' }, message),
    el(
      'div',
      { class: 'ui-loading-shapes', 'aria-hidden': 'true' },
      el('span', {}),
      el('span', {}),
      el('span', {}),
    ),
  );
}
export function loadingState({ el, title, heading = 'Tu espacio', message }) {
  return el(
    'div',
    { class: 'workspace ui-loading-view', 'aria-busy': 'true' },
    title(heading),
    loadingInline(el, message),
  );
}
// On phones the secondary filters fold under one "Filtros" control; on wider
// screens they stay open and the control is not shown (CSS). One listener for all.
const wideFilters = typeof matchMedia === 'function' ? matchMedia('(min-width: 701px)') : null;
wideFilters?.addEventListener('change', () => {
  for (const box of document.querySelectorAll('details.ui-filters')) box.open = wideFilters.matches;
});
export function collapseFilters(el, nodes, { active = 0 } = {}) {
  const box = el(
    'details',
    { class: 'ui-filters' },
    el('summary', {}, active ? 'Filtros (' + active + ')' : 'Filtros'),
    el('div', { class: 'ui-filters-body' }, ...nodes),
  );
  box.open = Boolean(wideFilters?.matches);
  return box;
}
export function revealField(field) {
  if (!field) return;
  for (let node = field.parentElement; node; node = node.parentElement)
    if (node.tagName === 'DETAILS') node.open = true;
}
export function arrangeEditor(form, kind) {
  form.classList.add('ui-editor');
  form.addEventListener('invalid', (event) => revealField(event.target), true);
  const description = form.querySelector('#workspace-description');
  if (description) description.rows = 2;
  const dates = form.querySelector('#workspace-plannedDate')?.closest('.workspace-form-pair');
  if (kind === 'task' && dates) {
    const group = document.createElement('fieldset');
    group.className = 'ui-date-group';
    const legend = document.createElement('legend');
    legend.textContent = 'Fechas opcionales';
    group.append(legend);
    dates.before(group);
    group.append(dates);
    const relations = form.querySelector('#workspace-projectId')?.closest('.workspace-form-pair');
    const recurrence = form.querySelector('details.workspace-optional');
    if (relations) {
      const optional = document.createElement('details');
      optional.className = 'ui-organization';
      const summary = document.createElement('summary');
      summary.textContent = 'Proyecto, objetivo y repetición';
      optional.append(summary);
      optional.open = Boolean(
        form.elements.projectId?.value ||
        form.elements.goalId?.value ||
        form.elements.frequency?.value,
      );
      relations.before(optional);
      optional.append(relations);
      if (recurrence) optional.append(recurrence);
    }
  }
  const actions = form.querySelector('.workspace-form-actions');
  if (actions) actions.classList.add('ui-savebar');
}
export function groupRecords(items) {
  const groups = new Map();
  for (const row of items) {
    if (!groups.has(row.entity)) groups.set(row.entity, []);
    groups.get(row.entity).push(row);
  }
  return [...groups.entries()];
}
