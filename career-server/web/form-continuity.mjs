// Ephemeral editor state only. No storage, network, autosave or source authority.
const editorSelector =
  'form[data-workspace-form],form[data-finance-form],form:has([data-target-write])';
export function snapshotForm(form) {
  if (!(form instanceof HTMLFormElement)) return null;
  return JSON.stringify(
    [...form.elements]
      .filter(
        (x) =>
          x instanceof HTMLInputElement ||
          x instanceof HTMLTextAreaElement ||
          x instanceof HTMLSelectElement,
      )
      .map((x) => [
        x.id,
        x.name,
        x.type,
        x.type === 'file'
          ? x.files.length
          : x.type === 'checkbox' || x.type === 'radio'
            ? x.checked
            : x instanceof HTMLSelectElement && x.multiple
              ? [...x.selectedOptions].map((v) => v.value)
              : x.value,
      ]),
  );
}
export function markFormSaved(form, submitted) {
  if (form && submitted !== null)
    document.dispatchEvent(new CustomEvent('grove:form-saved', { detail: { form, submitted } }));
}
export function createFormContinuity({ content, session, restoreRoute = () => {} }) {
  let tracked = null,
    baseline = null,
    origin = location.hash,
    context = null,
    dialog = null,
    decision = null,
    resolveDecision = null,
    priorFocus = null,
    lastEditorFocus = null;
  function mount() {
    const form = content.querySelector(editorSelector);
    if (form !== tracked) {
      tracked = form;
      lastEditorFocus = null;
      baseline = snapshotForm(form);
      origin = location.hash;
      context = session();
    }
  }
  const dirty = () => {
    mount();
    return Boolean(
      tracked &&
      tracked.isConnected &&
      context === session() &&
      session() &&
      snapshotForm(tracked) !== baseline,
    );
  };
  function finish(leave) {
    if (!resolveDecision) return;
    const resolve = resolveDecision;
    resolveDecision = null;
    const old = dialog;
    dialog = null;
    decision = null;
    if (old?.open) old.close();
    old?.remove();
    if (!leave && priorFocus?.isConnected) priorFocus.focus();
    priorFocus = null;
    resolve(leave);
  }
  function ask() {
    if (decision) return decision;
    priorFocus = lastEditorFocus?.isConnected ? lastEditorFocus : document.activeElement;
    dialog = document.createElement('dialog');
    dialog.className = 'form-leave-dialog';
    dialog.setAttribute('aria-labelledby', 'form-leave-title');
    dialog.setAttribute('aria-describedby', 'form-leave-description');
    const title = document.createElement('h2');
    title.id = 'form-leave-title';
    title.textContent = 'Tienes cambios sin guardar';
    const description = document.createElement('p');
    description.id = 'form-leave-description';
    description.textContent = 'Puedes seguir editando o salir y descartar estos cambios.';
    const actions = document.createElement('div');
    actions.className = 'form-leave-actions';
    const discard = document.createElement('button');
    discard.type = 'button';
    discard.className = 'secondary';
    discard.textContent = 'Salir sin guardar';
    const keep = document.createElement('button');
    keep.type = 'button';
    keep.className = 'primary';
    keep.textContent = 'Seguir editando';
    keep.autofocus = true;
    dialog.addEventListener('keydown', (event) => {
      if (event.key !== 'Tab') return;
      const first = discard,
        last = keep,
        focused = document.activeElement;
      if (event.shiftKey && (focused === first || !dialog.contains(focused))) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && (focused === last || !dialog.contains(focused))) {
        event.preventDefault();
        first.focus();
      }
    });
    discard.addEventListener('click', () => finish(true));
    keep.addEventListener('click', () => finish(false));
    dialog.addEventListener('cancel', (event) => {
      event.preventDefault();
      finish(false);
    });
    actions.append(discard, keep);
    dialog.append(title, description, actions);
    document.body.append(dialog);
    decision = new Promise((resolve) => {
      resolveDecision = resolve;
    });
    dialog.showModal();
    keep.focus();
    return decision;
  }
  async function beforeRoute(next) {
    if (!dirty() || next === origin) return true;
    const previous = origin,
      own = context,
      form = tracked;
    const leave = await ask();
    if (session() !== own) return false;
    if (!leave) {
      history.replaceState(null, '', previous || '#/home');
      restoreRoute();
      return false;
    }
    if (tracked === form) baseline = snapshotForm(form);
    return true;
  }
  async function beforeSignOut() {
    if (!dirty()) return true;
    const own = context,
      leave = await ask();
    return Boolean(leave && session() === own);
  }
  function saved(event) {
    const value = event.detail;
    if (value?.form === tracked && snapshotForm(tracked) === value.submitted)
      baseline = value.submitted;
  }
  function reset() {
    finish(false);
    tracked = null;
    baseline = null;
    context = null;
    lastEditorFocus = null;
    origin = location.hash;
  }
  function unload(event) {
    if (dirty()) {
      event.preventDefault();
      event.returnValue = '';
    }
  }
  function editorFocus(event) {
    if (tracked?.contains(event.target)) lastEditorFocus = event.target;
  }
  content.addEventListener('focusin', editorFocus);
  const observer = new MutationObserver(mount);
  observer.observe(content, { childList: true, subtree: true });
  document.addEventListener('grove:form-saved', saved);
  addEventListener('beforeunload', unload);
  return {
    mount,
    beforeRoute,
    beforeSignOut,
    reset,
    dispose() {
      reset();
      observer.disconnect();
      content.removeEventListener('focusin', editorFocus);
      document.removeEventListener('grove:form-saved', saved);
      removeEventListener('beforeunload', unload);
    },
  };
}
