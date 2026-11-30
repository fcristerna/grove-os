import { createNavigationHalo } from './navigation-halo.mjs';
import { workspaceRoute } from './workspace-domain.mjs';
export function createShell() {
  const panel = document.querySelector('#navigation-panel');
  const navigation = document.querySelector('#area-navigation');
  const toggle = document.querySelector('#navigation-toggle');
  const profile = document.querySelector('#profile-control');
  const menu = document.querySelector('#account-menu');
  const profileButton = document.querySelector('#profile-button');
  const capture = document.querySelector('#shell-capture');
  const header = capture.parentElement;
  const surfaceParent = document.querySelector('#surface-parent');
  const surfaceTitle = document.querySelector('#surface-title');
  const small = matchMedia('(max-width: 880px)');
  let sessionActive = false;
  const halo = createNavigationHalo(panel, navigation);

  function closeAccount() {
    if (menu.matches(':popover-open')) menu.hidePopover();
  }

  function closeNavigation({ returnFocus = false } = {}) {
    const wasOpen = panel.dataset.open === 'true';
    const needsFocus = returnFocus || panel.contains(document.activeElement);
    panel.dataset.open = 'false';
    toggle.setAttribute('aria-expanded', 'false');
    toggle.setAttribute('aria-label', 'Abrir menú de áreas');
    if (needsFocus && wasOpen && sessionActive && !toggle.hidden && small.matches) toggle.focus();
  }

  function openNavigation() {
    if (!sessionActive || !small.matches) return;
    closeAccount();
    panel.dataset.open = 'true';
    toggle.setAttribute('aria-expanded', 'true');
    toggle.setAttribute('aria-label', 'Cerrar menú de áreas');
    const first =
      navigation.querySelector('a[aria-current="page"]:not([hidden])') ??
      navigation.querySelector('a:not([hidden])');
    halo.align(false);
    first?.focus();
  }

  function size() {
    const focusWasInside = navigation.contains(document.activeElement);
    const keepAccountFocus =
      profile.contains(document.activeElement) || menu.contains(document.activeElement);
    const host = small.matches ? header : panel;
    if (profile.parentElement !== host) {
      closeAccount();
      host.append(profile);
      if (keepAccountFocus) profileButton.focus({ preventScroll: true });
    }
    closeNavigation();
    halo.align(false);
    if (small.matches && focusWasInside && sessionActive) toggle.focus();
  }
  small.addEventListener('change', size);
  size();

  toggle.addEventListener('click', () => {
    if (panel.dataset.open === 'true') closeNavigation();
    else openNavigation();
  });
  navigation.addEventListener('click', (event) => {
    if (event.target.closest('a') && small.matches) closeNavigation();
  });
  document.addEventListener('click', (event) => {
    if (
      small.matches &&
      panel.dataset.open === 'true' &&
      !panel.contains(event.target) &&
      !toggle.contains(event.target)
    )
      closeNavigation();
  });
  document.addEventListener('focusin', (event) => {
    if (
      small.matches &&
      panel.dataset.open === 'true' &&
      !panel.contains(event.target) &&
      !toggle.contains(event.target)
    )
      closeNavigation();
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && panel.dataset.open === 'true') {
      event.preventDefault();
      closeNavigation({ returnFocus: true });
    }
  });
  menu.addEventListener('beforetoggle', (event) => {
    if (event.newState === 'open') closeNavigation();
  });
  menu.addEventListener('toggle', () => {
    profileButton.setAttribute('aria-expanded', String(menu.matches(':popover-open')));
  });

  const labels = {
    home: 'Inicio',
    tasks: 'Organizar',
    projects: 'Proyectos',
    objectives: 'Objetivos',
    plan: 'Semana',
    notes: 'Notas',
    review: 'Revisión',
    drafts: 'Borradores',
    search: 'Buscar',
    career: 'Career',
    studies: 'Estudios',
    agenda: 'Agenda',
    cartera: 'Cartera',
    attention: 'Atención',
    studio: 'Studio',
    information: 'Información',
  };
  const subpages = {
    studies: { tasks: 'Pendientes', calendar: 'Calendario', schedule: 'Horario' },
    studio: { projects: 'Proyectos', tasks: 'Pendientes', notes: 'Notas', drafts: 'Borradores' },
    career: { applications: 'Candidaturas', targets: 'Objetivos' },
  };
  const sectionCovers = new Set([
    'tasks',
    'projects',
    'objectives',
    'plan',
    'notes',
    'drafts',
    'agenda',
    'attention',
    'cartera',
    'career',
  ]);
  const organizerPages = new Set([
    'projects',
    'objectives',
    'plan',
    'notes',
    'review',
    'drafts',
    'search',
  ]);
  const aliases = {
    '/hoy': '/home',
    '/carrera': '/career',
    '/estudios': '/studies',
    '/atencion': '/attention',
    '/proyectos': '/projects',
  };

  function route() {
    closeAccount();
    closeNavigation();
    const old = location.hash.slice(1).split('?')[0];
    if (aliases[old])
      history.replaceState(
        null,
        '',
        '#' + aliases[old] + (location.hash.includes('?') ? '?' + location.hash.split('?')[1] : ''),
      );
    const [key = 'home', view] = (location.hash.slice(2).split('?')[0] || 'home').split('/');
    const section = Object.hasOwn(labels, key) ? labels[key] : 'Grove OS';
    const tabs = Object.hasOwn(subpages, key) ? subpages[key] : null;
    const detail = tabs && Object.hasOwn(tabs, view) ? tabs[view] : null;
    const parentKey = detail ? key : organizerPages.has(key) ? 'tasks' : null;
    surfaceParent.hidden = !parentKey;
    if (parentKey) {
      surfaceParent.href = '#/' + parentKey;
      surfaceParent.textContent = labels[parentKey];
    }
    surfaceTitle.textContent = detail || section;
    const parts = (location.hash.slice(2).split('?')[0] || 'home').split('/');
    const record = parts.some(
      (part) => /^[0-9a-f-]{36}$/i.test(part) || part === 'new' || part === 'edit',
    );
    // Every list view of a section uses the section face; records and forms keep the reading face.
    const listView =
      !record &&
      ((sectionCovers.has(key) && !view) ||
        key === 'studio' ||
        (key === 'career' && ['applications', 'targets'].includes(view) && parts.length === 2));
    document.documentElement.toggleAttribute('data-section-cover', listView);
    // The top bar repeats the heading on wide screens; it keeps only the path on subpages.
    document.documentElement.toggleAttribute('data-ui-subpage', Boolean(parentKey));
    // The global "Crear pendiente" yields to an in-page create that carries context, and to forms.
    const ownCreate =
      (record && parts.some((part) => part === 'new' || part === 'edit')) ||
      ((key === 'studies' || key === 'studio') &&
        (!view || view === 'tasks' || view === 'projects')) ||
      key === 'plan' ||
      (key === 'projects' && record);
    document.documentElement.toggleAttribute('data-ui-own-create', ownCreate);
    const task =
      key === 'tasks' && (!view || view === 'new') ? workspaceRoute(location.hash) : null;
    const contextual =
      task &&
      (task.area || task.projectId || task.goalId || task.parentId || task.day || task.draft);
    document.documentElement.toggleAttribute(
      'data-general-task-view',
      Boolean(task?.valid && !contextual),
    );
  }
  addEventListener('hashchange', route);
  route();

  return {
    restoreRoute: route,
    setSession(active, grants = []) {
      sessionActive = active;
      route();
      panel.hidden = !active;
      toggle.hidden = !active;
      profile.hidden = !active;
      capture.hidden = !active || !grants.includes('personal:write');
      document.querySelector('.personal-nav-link').hidden =
        !active || !grants.includes('personal:read');
      document.querySelector('.agenda-nav-link').hidden =
        !active || !grants.includes('attention-local:read');
      document.querySelector('.studio-link').hidden = !active || !grants.includes('personal:read');
      document.querySelector('#system-menu-link').hidden = !active || false;
      document.documentElement.dataset.session = active ? 'active' : 'inactive';
      halo.align(false);
      if (!active) {
        closeAccount();
        closeNavigation();
        profileButton.setAttribute('aria-expanded', 'false');
      }
    },
  };
}
