import { carteraChart } from './section-charts.mjs';
import { snapshotForm, markFormSaved } from './form-continuity.mjs';
import { loadingState, collapseFilters } from './ui-helpers.mjs';
import {
  currencies,
  directions,
  financeStatuses,
  UUID,
  civilDate,
  today,
  dateLabel,
  money,
  moneyInput,
  amountInput,
  financeHref,
  financeRoute,
  financeQuery,
  financeListHref,
  financeFilters,
  financeRead,
  validateFinanceRecord,
  validateFinancePage,
  validateFinanceDashboard,
  validateFinanceActionResult,
} from './day-domain.mjs';
import { createNavigationContext } from './navigation-context.mjs';
import { readRates, carteraEstimate } from './exchange-rates.mjs';
const compact = (...a) => a.filter((v) => v !== null && v !== undefined && v !== false);
export function createFinance({
  content,
  api,
  epoch,
  el,
  title,
  p,
  link,
  announce,
  externalPendingNotice = () => null,
}) {
  const E = (tag, attrs, ...nodes) => el(tag, attrs, ...compact(...nodes));
  let active = false,
    grants = [],
    serial = 0,
    pending = null,
    saving = false,
    lastReceipt = null,
    uiReceiptSeen = null;
  const uiContext = createNavigationContext({
    epoch,
    focusIds: ['finance-q', 'finance-currency-filter', 'finance-direction-filter'],
    classify(hash) {
      const value = financeRoute(hash),
        detail = ['detail', 'payment'].includes(value.mode),
        form = ['new', 'edit', 'record-payment', 'reverse'].includes(value.mode);
      return {
        valid: value.valid,
        key: detail
          ? 'finance:' + (value.mode === 'payment' ? 'payment:' : 'obligation:') + value.id
          : form
            ? 'finance-form:' + value.path
            : 'finance-list',
        rememberable: value.mode === 'list' || detail,
        acceptsOrigin: detail || form,
        record: detail,
        promotable: value.mode === 'new',
        family: value.mode === 'payment' ? 'payment' : 'obligation',
      };
    },
  });
  const r = () => financeRoute(location.hash),
    handles = () => r().valid,
    canRead = () => active && grants.includes('finance-local:read'),
    canWrite = () => active && grants.includes('finance-local:write');
  const linkTo = (text, href, cls = '') => link(text, href, cls),
    focus = (w) => {
      if (w) content.querySelector('#main-title')?.focus();
      const at = epoch(),
        request = serial,
        hash = location.hash;
      uiContext.watch(
        content,
        () => active && at === epoch() && request === serial && hash === location.hash,
      );
    };
  const button = (text, fn, cls = 'secondary', action = '') => {
    const b = E(
      'button',
      { type: 'button', class: cls, ...(action ? { 'data-finance-action': action } : {}) },
      text,
    );
    b.addEventListener('click', fn);
    return b;
  };
  const input = (name, type, value = '', extra = {}) =>
    type === 'textarea'
      ? E(
          'textarea',
          { id: 'finance-' + name, name, rows: 4, maxlength: 2000, ...extra },
          value ?? '',
        )
      : E('input', {
          id: 'finance-' + name,
          name,
          type,
          value: value ?? '',
          ...(type === 'date' ? { min: '1900-01-01', max: '2200-12-31' } : { autocomplete: 'off' }),
          ...extra,
        });
  const label = (text, field, help) => {
    if (!field.id) field.id = 'app-field-' + crypto.randomUUID();
    const helpId = field.id + '-help';
    if (help) field.setAttribute('aria-describedby', helpId);
    return E(
      'div',
      { class: 'ops-field' },
      E('label', { for: field.id }, text),
      field,
      help ? E('small', { id: helpId }, help) : null,
    );
  };
  const select = (name, values, value) => {
    const e = E(
      'select',
      { id: 'finance-' + name, name },
      ...Object.entries(values).map(([v, t]) => E('option', { value: v }, t)),
    );
    e.value = value;
    return e;
  };
  const writeButton = (text, action) =>
    E(
      'button',
      { type: 'submit', class: 'primary', 'data-finance-write': '', 'data-finance-action': action },
      text,
    );
  function consumeConfirmedWrite(hash) {
    if (!lastReceipt || !UUID.test(lastReceipt.id ?? '') || lastReceipt.id === uiReceiptSeen)
      return hash;
    uiReceiptSeen = lastReceipt.id;
    return uiContext.invalidateCursors(hash);
  }
  function navigate(hash, replace = false) {
    const fromHash = location.hash;
    hash = consumeConfirmedWrite(hash);
    const from = financeRoute(fromHash),
      target = financeRoute(hash);
    uiContext.rebindOrigin(fromHash, hash);
    if (
      replace &&
      ['edit', 'record-payment', 'reverse'].includes(from.mode) &&
      target.valid &&
      target.mode === 'detail'
    ) {
      let observed = uiContext.backHref('finance-form:' + from.path, '', fromHash);
      let parent = financeRoute(observed);
      if (
        parent.valid &&
        parent.mode === 'payment' &&
        from.mode === 'reverse' &&
        parent.id === from.id
      ) {
        observed = uiContext.backHref('finance:payment:' + parent.id, '', observed);
        parent = financeRoute(observed);
      }
      if (parent.valid && parent.mode === 'detail' && parent.id === target.id) {
        const query = new URLSearchParams(observed.split('?')[1] ?? '');
        query.delete('cursor');
        hash = '#' + parent.path + (query.size ? '?' + query : '');
      }
    }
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
    uiContext.reset();
    grants = [...next];
    active = true;
    dropStalePending();
  }
  function leave() {
    uiContext.leave(content);
    serial++;
  }
  function reset() {
    leave();
    uiContext.reset();
    active = false;
    grants = [];
    pending = null;
    saving = false;
    lastReceipt = null;
    uiReceiptSeen = null;
  }
  function dropStalePending() {
    if (pending && pending.originEpoch !== epoch()) {
      pending = null;
      saving = false;
    }
  }
  function pendingNotice() {
    dropStalePending();
    if (!pending) return null;
    const retry = button(
      saving ? 'Comprobando…' : 'Comprobar guardado',
      () => void save(),
      'secondary',
      'retry',
    );
    retry.disabled = saving || !canWrite();
    return E(
      'aside',
      { class: 'ops-pending', role: 'status', 'data-finance-pending': '' },
      E(
        'p',
        {},
        saving
          ? 'Guardando el registro en este equipo…'
          : 'Este guardado no está confirmado. Comprueba el mismo intento para evitar duplicarlo.',
      ),
      retry,
    );
  }
  function sync() {
    dropStalePending();
    for (const b of content.querySelectorAll('[data-finance-write]'))
      b.disabled = !canWrite() || saving || Boolean(pending);
    for (const field of content.querySelectorAll(
      '[data-finance-form] input,[data-finance-form] select,[data-finance-form] textarea',
    ))
      field.disabled = !canWrite() || saving || Boolean(pending);
    for (const n of content.querySelectorAll('[data-finance-pending]')) {
      if (!pending) {
        n.remove();
        continue;
      }
      const b = n.querySelector('[data-finance-action=retry]');
      if (b) {
        b.disabled = saving || !canWrite();
        b.textContent = saving ? 'Comprobando…' : 'Comprobar guardado';
      }
    }
  }
  const changed = () => {
    const error = Error('snapshot_changed');
    error.code = 'snapshot_changed';
    error.status = 409;
    return error;
  };
  const sameVersion = (a, b) => a.id === b.id && a.source === b.source && a.version === b.version;
  const errors = Object.freeze({
    version_conflict:
      'Hay una versión más reciente. Tus campos siguen aquí; relee el registro antes de guardar de nuevo.',
    request_conflict:
      'Este recibo pertenece a otro cambio. Revisa lo guardado antes de intentarlo otra vez.',
    overpayment: 'El importe supera lo pendiente según tus registros. Revisa la cantidad.',
    currency_mismatch: 'La moneda del registro debe coincidir con la obligación.',
    payment_history_currency_direction_locked:
      'La moneda y el sentido no cambian después de registrar un pago.',
    payment_history: 'La moneda y el sentido no cambian después de registrar un pago.',
    recorded_payments_exist:
      'Primero revierte los registros de pago antes de cancelar la obligación.',
    obligation_cancelled: 'Esta obligación está cancelada. Recupérala antes de registrar un pago.',
    obligation_archived: 'Recupera la obligación archivada antes de cambiarla.',
    payment_already_reversed: 'Este registro de pago ya está revertido.',
    amount_below_recorded: 'El importe no puede ser menor que los pagos registrados.',
    obligation_capacity:
      'Esta Cartera alcanzó el límite de registros. Conserva tus campos y revisa el espacio local.',
    payment_capacity: 'Se alcanzó el límite de registros de pago. Este cambio no se guardó.',
    receipt_capacity: 'Se alcanzó el límite de recibos locales. Este cambio no se guardó.',
    storage_capacity: 'El almacenamiento local alcanzó su límite. Este cambio no se guardó.',
  });
  function submit(action, after) {
    if (!canWrite()) {
      announce('Esta sesión sólo permite consultar Cartera.', 'error');
      return;
    }
    if (pending || saving) {
      announce('Primero comprueba el guardado pendiente.', 'error');
      return;
    }
    const form = content.querySelector('form[data-finance-form]');
    pending = {
      form,
      formSnapshot: snapshotForm(form),
      action: Object.freeze({
        ...action,
        ...(action.changes ? { changes: Object.freeze({ ...action.changes }) } : {}),
        idempotency_key: crypto.randomUUID(),
      }),
      after,
      originHash: location.hash,
      originEpoch: epoch(),
    };
    void save();
  }
  async function save() {
    dropStalePending();
    if (!active || !pending || saving) return;
    if (!canWrite()) {
      announce('Esta sesión no permite comprobar el guardado pendiente.', 'error');
      return;
    }
    const attempt = pending,
      at = epoch(),
      hash = location.hash,
      request = serial;
    saving = true;
    sync();
    try {
      const response = await api('/api/finance-local/actions', attempt.action),
        value = await response.json();
      if (!active || at !== epoch() || pending !== attempt) return;
      if (response.ok) {
        validateFinanceActionResult(value, attempt.action);
        markFormSaved(attempt.form, attempt.formSnapshot);
        lastReceipt = value.receipt;
        pending = null;
        if (
          hash === location.hash &&
          request === serial &&
          handles() &&
          hash === attempt.originHash
        ) {
          saving = false;
          if (attempt.after) attempt.after(value);
          else navigate(financeHref(value.record.entity, value.record.id), true);
          announce(
            value.outcome === 'duplicate'
              ? 'Registro confirmado. El reintento no duplicó el cambio.'
              : attempt.action.type === 'record_payment'
                ? 'Pago registrado aquí. No se ejecutó un movimiento bancario.'
                : attempt.action.type === 'reverse_payment'
                  ? 'Registro revertido. El historial original se conserva.'
                  : 'Guardado en tu Cartera local.',
          );
        }
      } else if ([400, 403, 404, 409, 413, 422].includes(response.status)) {
        pending = null;
        const message = Object.hasOwn(errors, value.error)
          ? errors[value.error]
          : 'No se guardó el cambio. Revisa los campos y el acceso. Tus campos siguen en el formulario.';
        announce(message, 'error');
        if (hash === location.hash && request === serial && hash === attempt.originHash) {
          content.querySelector('.ops-rejected')?.remove();
          const box = E(
            'aside',
            { class: 'ops-notice ops-rejected', role: 'alert' },
            E('p', {}, message),
          );
          if (value.error === 'version_conflict')
            box.append(
              button(
                'Releer versión guardada',
                () => {
                  if (
                    active &&
                    epoch() === attempt.originEpoch &&
                    location.hash === attempt.originHash &&
                    handles()
                  )
                    void render();
                },
                'secondary',
                'reload',
              ),
            );
          (content.querySelector('.ops') ?? content).append(box);
        }
      } else throw Error('finance_save_unconfirmed');
    } catch (error) {
      if (active && at === epoch() && pending === attempt && error.status !== 401) {
        announce('No se pudo confirmar el guardado. Puedes comprobar el mismo intento.', 'error');
        if (hash === location.hash && request === serial && hash === attempt.originHash) {
          const box = pendingNotice();
          if (box && !content.querySelector('[data-finance-action=retry]'))
            (content.querySelector('.ops') ?? content).prepend(box);
        }
      }
    } finally {
      if (active && at === epoch()) {
        saving = false;
        sync();
      }
    }
  }
  function nav() {
    return E(
      'nav',
      { class: 'ops-nav', 'aria-label': 'Cartera personal' },
      linkTo('Registros', '#/cartera'),
      linkTo('Atención', '#/attention'),
      linkTo('Agenda', '#/agenda'),
      grants.includes('cartera:read')
        ? linkTo('Ejemplos', '#/cartera/examples', 'ops-nav-secondary')
        : null,
    );
  }
  function frame(heading, description, action = null) {
    const root = E(
      'div',
      { class: 'ops ops-finance', 'data-finance-view': r().mode },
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
      externalPendingNotice(),
    );
    content.replaceChildren(root);
    return root;
  }
  function notice() {
    return E(
      'p',
      { class: 'ops-disclaimer' },
      'Cartera refleja lo que registras aquí. No consulta cuentas bancarias, no ejecuta pagos y no certifica un saldo.',
    );
  }
  function facts(record) {
    const rows =
      record.entity === 'obligation'
        ? [
            ['Tipo', directions[record.direction]],
            ['Importe', money(record.amountMinor, record.currency)],
            ['Registrado', money(record.paidMinor, record.currency)],
            ['Pendiente', money(record.remainingMinor, record.currency)],
            ['Vence', dateLabel(record.dueDate)],
            ['Estado', financeStatuses[record.status]],
          ]
        : [
            ['Importe registrado', money(record.amountMinor, record.currency)],
            ['Fecha que registraste', dateLabel(record.paidOn)],
            ['Estado', financeStatuses[record.status]],
          ];
    return E(
      'dl',
      { class: 'ops-facts' },
      ...rows.flatMap(([k, v]) => [E('dt', {}, k), E('dd', {}, v)]),
    );
  }
  function rows(page) {
    return E(
      'ul',
      { class: 'ops-records' },
      ...page.items.map((row) =>
        E(
          'li',
          { 'data-finance-record': row.id, 'data-version': String(row.version) },
          E(
            'div',
            {},
            linkTo(row.title, financeHref('obligation', row.id), 'ops-record-title'),
            E(
              'p',
              { class: 'ops-meta' },
              directions[row.direction] +
                (row.status !== 'open' ? ' · ' + financeStatuses[row.status] : '') +
                (row.dueDate ? ' · Vence ' + dateLabel(row.dueDate) : ' · Sin vencimiento'),
            ),
          ),
          E(
            'div',
            { class: 'ops-record-amount' },
            E('strong', {}, money(row.remainingMinor, row.currency)),
            E('small', {}, 'pendiente'),
          ),
        ),
      ),
    );
  }
  function totals(dashboard) {
    if (!dashboard) return null;
    validateFinanceDashboard(dashboard);
    if (!dashboard.totals.length) return null;
    return E(
      'section',
      { class: 'ops-finance-summary', 'aria-label': 'Totales pendientes' },
      E(
        'ul',
        { class: 'ops-money-totals' },
        ...dashboard.totals.map((row) =>
          E(
            'li',
            {},
            E('span', {}, directions[row.direction]),
            E('strong', {}, money(row.remainingMinor, row.currency)),
            E(
              'small',
              {},
              row.obligationCount === 1 ? '1 registro' : row.obligationCount + ' registros',
            ),
          ),
        ),
      ),
    );
  }
  function pagination(page, route) {
    return E(
      'nav',
      { class: 'ops-pagination', 'aria-label': 'Páginas de Cartera' },
      page.total > page.items.length || route.cursor
        ? E(
            'p',
            { class: 'ops-meta' },
            page.items.length +
              ' de ' +
              page.total +
              ' registros' +
              (route.cursor ? ' · Continuación' : ''),
          )
        : null,
      route.cursor
        ? linkTo('Volver al inicio', financeListHref(route, { cursor: '' }), 'secondary')
        : null,
      page.nextCursor
        ? linkTo(
            'Siguiente página',
            financeListHref(route, { cursor: page.nextCursor }),
            'secondary',
          )
        : null,
    );
  }
  function filterTools(route, { bare = false } = {}) {
    const search = input('q', 'search', route.q, {
        maxlength: 100,
        placeholder: 'Buscar en tus registros',
      }),
      form = E(
        'form',
        { class: 'ops-search-form' },
        label('Buscar en Cartera', search),
        E('button', { type: 'submit', class: 'secondary' }, 'Buscar'),
      );
    form.addEventListener('submit', (e) => {
      e.preventDefault();
      navigate(financeListHref(route, { q: search.value.trim(), cursor: '' }));
    });
    const currency = select(
        'currency-filter',
        { '': 'Todas las monedas', ...currencies },
        route.currency,
      ),
      direction = select(
        'direction-filter',
        { '': 'Ambos sentidos', ...directions },
        route.direction,
      );
    for (const [key, node] of [
      ['currency', currency],
      ['direction', direction],
    ])
      node.addEventListener('change', () =>
        navigate(financeListHref(route, { [key]: node.value, cursor: '' })),
      );
    return E(
      'div',
      {},
      E(
        'nav',
        { class: 'ops-tabs', 'aria-label': 'Estado de registros' },
        ...Object.entries({
          pending: 'Pendientes',
          recorded_paid: 'Importes registrados',
          cancelled: 'Cancelados',
          archived: 'Archivados',
          all: 'Todos',
        }).map(([value, text]) =>
          linkTo(
            text,
            financeListHref(route, { filter: value, cursor: '' }),
            route.filter === value ? 'is-current' : '',
          ),
        ),
      ),
      bare
        ? null
        : E(
            'div',
            { class: 'ops-filters' },
            form,
            collapseFilters(E, [label('Moneda', currency), label('Tipo', direction)], {
              active: (route.currency ? 1 : 0) + (route.direction ? 1 : 0),
            }),
          ),
    );
  }
  function drawList(page, dashboard, route, wantFocus, rates = null) {
    validateFinancePage(page, 'obligation');
    const root = frame(
      'Cartera',
      null,
      canWrite() ? linkTo('Crear registro', '#/cartera/new', 'primary') : null,
    );
    const nothing =
      page.total === 0 && !route.cursor && !route.q && !route.currency && !route.direction;
    const summary = totals(dashboard);
    const whole = !route.q && !route.currency && !route.direction && !route.cursor;
    root.append(
      ...compact(
        summary,
        summary && whole
          ? carteraEstimate({ E, dashboard, rates, today: today(), directions })
          : null,
        filterTools(route, { bare: nothing }),
        page.items.length
          ? rows(page)
          : E(
              'section',
              { class: 'ops-empty' },
              E(
                'h2',
                {},
                route.q ? 'No hay coincidencias.' : 'Aún no hay registros en esta vista.',
              ),
              E(
                'p',
                {},
                route.q
                  ? 'Prueba otra palabra o cambia los filtros.'
                  : 'Puedes capturar una obligación sin conectar ningún servicio.',
              ),
            ),
        pagination(page, route),
        notice(),
      ),
    );
    if (summary && whole)
      void carteraChart(root.querySelector('[data-exchange-estimate]') ?? summary, {
        api,
        day: today(),
        rates,
      });
    sync();
    focus(wantFocus);
  }
  function editor(record, wantFocus) {
    const root = frame(record ? 'Editar registro' : 'Crear registro', null);
    root.prepend(
      linkTo(
        record ? 'Volver al registro' : 'Volver a Cartera',
        uiContext.backHref(
          'finance-form:' + r().path,
          record ? financeHref('obligation', record.id) : '#/cartera',
          location.hash,
        ),
        'back',
      ),
    );
    const titleField = input('title', 'text', record?.title ?? '', {
        maxlength: 200,
        required: true,
      }),
      direction = select('direction', directions, record?.direction ?? 'payable'),
      currency = select('currency', currencies, record?.currency ?? 'MXN'),
      amount = input('amount', 'text', record ? amountInput(record.amountMinor) : '', {
        inputmode: 'decimal',
        required: true,
        placeholder: '0.00',
      }),
      due = input('dueDate', 'date', record?.dueDate ?? ''),
      note = input('note', 'textarea', record?.note ?? '');
    const form = E(
      'form',
      { class: 'ops-form', 'data-finance-form': record ? 'edit' : 'create' },
      label('Qué quieres registrar', titleField),
      E('div', { class: 'ops-form-pair' }, label('Tipo', direction), label('Moneda', currency)),
      label('Importe', amount, 'Hasta dos decimales, sin separadores de miles.'),
      label('Vence el', due, 'Déjalo vacío si no hay una fecha conocida.'),
      label('Nota', note),
      E(
        'div',
        { class: 'ops-form-actions' },
        writeButton(record ? 'Guardar cambios' : 'Crear registro', record ? 'save' : 'create'),
      ),
    );
    amount.addEventListener('input', () => amount.setCustomValidity(''));
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      let minor;
      try {
        minor = moneyInput(amount.value);
      } catch {
        amount.setCustomValidity('Escribe un importe mayor que cero, con hasta dos decimales.');
        amount.reportValidity();
        return;
      }
      if (!form.reportValidity()) return;
      const fields = {
        title: titleField.value.trim(),
        direction: direction.value,
        currency: currency.value,
        amountMinor: minor,
        dueDate: due.value || null,
        note: note.value.trim(),
      };
      if (record) {
        const changes = Object.fromEntries(
          Object.entries(fields).filter(([k, v]) => record[k] !== v),
        );
        if (!Object.keys(changes).length) {
          announce('Los cambios ya están guardados.');
          return;
        }
        submit(
          {
            type: 'update_obligation',
            obligationId: record.id,
            expectedVersion: record.version,
            changes,
          },
          () => navigate(financeHref('obligation', record.id), true),
        );
      } else
        submit({ type: 'create_obligation', ...fields }, (v) =>
          navigate(financeHref('obligation', v.obligation.id), true),
        );
    });
    root.append(form, notice());
    sync();
    focus(wantFocus);
  }
  function detail(record, payments, route, wantFocus) {
    validateFinanceRecord(record, 'obligation');
    validateFinancePage(payments, 'payment');
    const root = frame(
      record.title,
      'Un registro manual; puedes corregirlo sin perder su historial.',
    );
    root.prepend(
      linkTo(
        'Volver a Cartera',
        uiContext.backHref('finance:obligation:' + record.id, '#/cartera'),
        'back',
      ),
    );
    root.dataset.financeRecord = record.id;
    root.dataset.version = String(record.version);
    if (record.archived)
      root.append(
        E(
          'p',
          { class: 'ops-notice' },
          'Este registro está archivado. Recuperarlo conserva su identidad y sus pagos.',
        ),
      );
    root.append(facts(record));
    if (record.note)
      root.append(
        E('section', { class: 'ops-note' }, E('h2', {}, 'Nota'), E('p', {}, record.note)),
      );
    if (canWrite()) {
      const actions = E(
        'div',
        { class: 'ops-actions' },
        !record.archived
          ? linkTo('Editar', financeHref('obligation', record.id) + '/edit', 'secondary')
          : null,
        !record.archived && !record.cancelled && record.remainingMinor > 0
          ? linkTo(
              'Registrar pago',
              financeHref('obligation', record.id) + '/payments/new',
              'primary',
            )
          : null,
      );
      const archive = button(
        record.archived ? 'Recuperar registro' : 'Archivar registro',
        () =>
          submit(
            {
              type: 'set_obligation_archived',
              obligationId: record.id,
              expectedVersion: record.version,
              archived: !record.archived,
            },
            () => void render(),
          ),
        'ops-text-button',
        'archive',
      );
      archive.setAttribute('data-finance-write', '');
      actions.append(archive);
      if (!record.archived) {
        const cancel = button(
          record.cancelled ? 'Reactivar obligación' : 'Cancelar obligación',
          () =>
            submit(
              {
                type: 'set_obligation_cancelled',
                obligationId: record.id,
                expectedVersion: record.version,
                cancelled: !record.cancelled,
              },
              () => void render(),
            ),
          'ops-text-button',
          'cancel',
        );
        cancel.setAttribute('data-finance-write', '');
        actions.append(cancel);
      }
      root.append(actions);
    } else
      root.append(
        E(
          'p',
          { class: 'ops-muted' },
          'Acceso de consulta. Los importes no se pueden cambiar desde esta sesión.',
        ),
      );
    root.append(
      E(
        'section',
        { class: 'ops-related' },
        E('h2', {}, 'Registros de pago'),
        payments.items.length
          ? E(
              'ul',
              { class: 'ops-payment-rows' },
              ...payments.items.map((row) =>
                E(
                  'li',
                  { 'data-finance-record': row.id, 'data-version': String(row.version) },
                  E(
                    'div',
                    {},
                    linkTo(money(row.amountMinor, row.currency), financeHref('payment', row.id)),
                    E(
                      'span',
                      { class: 'ops-meta' },
                      dateLabel(row.paidOn) + ' · ' + financeStatuses[row.status],
                    ),
                  ),
                  row.status === 'recorded' && canWrite()
                    ? linkTo(
                        'Revertir registro',
                        financeHref('payment', row.id) + '/reverse',
                        'ops-text-link',
                      )
                    : null,
                ),
              ),
            )
          : E('p', { class: 'ops-muted' }, 'Todavía no hay pagos registrados aquí.'),
        E(
          'nav',
          { class: 'ops-pagination', 'aria-label': 'Páginas de registros de pago' },
          E(
            'p',
            { class: 'ops-meta' },
            payments.items.length +
              ' de ' +
              payments.total +
              ' registros de pago' +
              (route.cursor ? ' · Continuación' : ''),
          ),
          route.cursor
            ? linkTo('Volver al primer pago', financeHref('obligation', record.id), 'secondary')
            : null,
          payments.nextCursor
            ? linkTo(
                'Más registros de pago',
                financeHref('obligation', record.id) +
                  '?cursor=' +
                  encodeURIComponent(payments.nextCursor),
                'secondary',
              )
            : null,
        ),
      ),
    );
    if (lastReceipt?.obligationId === record.id)
      root.append(
        E(
          'details',
          { class: 'ops-receipt' },
          E('summary', {}, 'Recibo del último guardado'),
          E('code', {}, JSON.stringify(lastReceipt)),
        ),
      );
    root.append(notice());
    sync();
    focus(wantFocus);
  }
  function paymentForm(obligation, wantFocus) {
    const root = frame(
      'Registrar pago',
      'Guardarás un dato en tu Cartera. Este formulario no mueve dinero.',
    );
    root.prepend(
      linkTo(
        'Volver al registro',
        uiContext.backHref(
          'finance-form:' + r().path,
          financeHref('obligation', obligation.id),
          location.hash,
        ),
        'back',
      ),
    );
    root.append(
      E('h2', {}, obligation.title),
      E(
        'p',
        { class: 'ops-payment-limit' },
        'Pendiente: ' + money(obligation.remainingMinor, obligation.currency),
      ),
    );
    if (obligation.cancelled || obligation.archived || obligation.remainingMinor === 0) {
      root.append(
        E(
          'p',
          { class: 'ops-notice' },
          'Este registro no admite otro pago. Revisa su estado y su historial.',
        ),
      );
      focus(wantFocus);
      return;
    }
    const amount = input('amount', 'text', amountInput(obligation.remainingMinor), {
        required: true,
        inputmode: 'decimal',
      }),
      paidOn = input('paidOn', 'date', today(), { required: true }),
      note = input('note', 'textarea', '');
    const form = E(
      'form',
      { class: 'ops-form', 'data-finance-form': 'payment' },
      label('Importe que registras · ' + obligation.currency, amount),
      label('Fecha del pago que registras', paidOn),
      label('Nota', note),
      writeButton('Registrar pago', 'record-payment'),
    );
    amount.addEventListener('input', () => amount.setCustomValidity(''));
    form.addEventListener('submit', (e) => {
      e.preventDefault();
      let minor;
      try {
        minor = moneyInput(amount.value);
        if (minor > obligation.remainingMinor) throw Error();
      } catch {
        amount.setCustomValidity('El importe debe ser mayor que cero y no superar lo pendiente.');
        amount.reportValidity();
        return;
      }
      if (!form.reportValidity()) return;
      submit(
        {
          type: 'record_payment',
          obligationId: obligation.id,
          expectedObligationVersion: obligation.version,
          amountMinor: minor,
          currency: obligation.currency,
          paidOn: paidOn.value,
          note: note.value.trim(),
        },
        () => navigate(financeHref('obligation', obligation.id), true),
      );
    });
    root.append(form, notice());
    sync();
    focus(wantFocus);
  }
  function paymentDetail(payment, obligation, wantFocus) {
    const root = frame('Registro de pago', obligation.title);
    root.prepend(
      linkTo(
        'Volver a la obligación',
        uiContext.backHref(
          'finance:payment:' + payment.id,
          financeHref('obligation', obligation.id),
        ),
        'back',
      ),
    );
    root.dataset.financeRecord = payment.id;
    root.dataset.version = String(payment.version);
    root.append(
      ...compact(facts(payment), payment.note ? E('p', { class: 'ops-note' }, payment.note) : null),
    );
    if (payment.status === 'reversed')
      root.append(
        E(
          'section',
          { class: 'ops-notice' },
          E('h2', {}, 'Por qué se revirtió'),
          E('p', {}, payment.reversalReason),
        ),
      );
    else if (canWrite())
      root.append(
        linkTo('Revertir registro', financeHref('payment', payment.id) + '/reverse', 'secondary'),
      );
    root.append(notice());
    sync();
    focus(wantFocus);
  }
  function reversalForm(payment, obligation, wantFocus) {
    const root = frame(
      'Revertir registro',
      'Corregirás este dato local. El pago original seguirá en el historial.',
    );
    const back = uiContext.backHref(
      'finance-form:' + r().path,
      financeHref('payment', payment.id),
      location.hash,
    );
    root.prepend(
      linkTo(
        financeRoute(back).mode === 'detail' ? 'Volver a la obligación' : 'Volver al pago',
        back,
        'back',
      ),
    );
    root.append(E('h2', {}, obligation.title), facts(payment));
    if (payment.status !== 'recorded') {
      root.append(E('p', { class: 'ops-notice' }, 'Este registro ya se revirtió.'));
      focus(wantFocus);
      return;
    }
    const reason = input('reason', 'textarea', '', { maxlength: 500, required: true });
    const form = E(
      'form',
      { class: 'ops-form', 'data-finance-form': 'reversal' },
      label('Por qué lo reviertes', reason),
      writeButton('Revertir registro', 'reverse'),
    );
    form.addEventListener('submit', (e) => {
      e.preventDefault();
      if (form.reportValidity())
        submit(
          {
            type: 'reverse_payment',
            paymentId: payment.id,
            expectedVersion: payment.version,
            expectedObligationVersion: obligation.version,
            reason: reason.value.trim(),
          },
          () => navigate(financeHref('obligation', obligation.id), true),
        );
    });
    root.append(form, notice());
    sync();
    focus(wantFocus);
  }
  async function render({ focusTitle = false } = {}) {
    const initialHash = location.hash,
      normalized = consumeConfirmedWrite(initialHash);
    if (normalized !== initialHash) {
      navigate(normalized, true);
      return;
    }
    uiContext.begin(content);
    const route = r(),
      at = epoch(),
      request = ++serial,
      hash = location.hash;
    if (!active) return;
    const current = () => active && at === epoch() && request === serial && hash === location.hash;
    if (!canRead()) {
      content.replaceChildren(
        title('Cartera no disponible'),
        p('Esta sesión no permite consultar tus registros de Cartera.'),
      );
      return;
    }
    if (!route.valid) {
      content.replaceChildren(
        title('Página no encontrada'),
        linkTo('Volver a Cartera', '#/cartera'),
      );
      return;
    }
    if (['new', 'edit', 'record-payment', 'reverse'].includes(route.mode) && !canWrite()) {
      frame('Acceso de consulta', 'Puedes revisar los registros guardados.');
      focus(focusTitle);
      return;
    }
    content.replaceChildren(
      loadingState({
        el: E,
        title,
        heading: 'Cartera',
        message: 'Consultando lo guardado en este equipo…',
      }),
    );
    try {
      if (route.mode === 'list') {
        const [page, dashboard, rates] = await Promise.all([
          financeRead(api, 'read', {
            view: 'obligations',
            limit: 40,
            cursor: route.cursor || null,
            filters: financeFilters(route),
          }),
          financeRead(api, 'read', { view: 'dashboard', today: today() }),
          readRates(api).catch(() => null),
        ]);
        if (!current()) return;
        validateFinancePage(page, 'obligation');
        validateFinanceDashboard(dashboard);
        if (page.revision !== dashboard.revision) throw changed();
        drawList(page, dashboard, route, focusTitle, rates);
        return;
      }
      if (route.mode === 'new') {
        if (current()) editor(null, focusTitle);
        return;
      }
      if (['payment', 'reverse'].includes(route.mode)) {
        const value = await financeRead(api, 'get', { entity: 'payment', id: route.id });
        if (!current()) return;
        const payment = validateFinanceRecord(value.record, 'payment');
        const own = await financeRead(api, 'get', {
          entity: 'obligation',
          id: payment.obligationId,
        });
        if (!current()) return;
        const obligation = validateFinanceRecord(own.record, 'obligation');
        const again = await financeRead(api, 'get', { entity: 'payment', id: route.id });
        if (!current()) return;
        const stable = validateFinanceRecord(again.record, 'payment');
        if (!sameVersion(payment, stable)) throw changed();
        route.mode === 'reverse'
          ? reversalForm(stable, obligation, focusTitle)
          : paymentDetail(stable, obligation, focusTitle);
        return;
      }
      const value = await financeRead(api, 'get', { entity: 'obligation', id: route.id });
      if (!current()) return;
      const obligation = validateFinanceRecord(value.record, 'obligation');
      if (route.mode === 'edit') {
        editor(obligation, focusTitle);
        return;
      }
      if (route.mode === 'record-payment') {
        paymentForm(obligation, focusTitle);
        return;
      }
      const payments = await financeRead(api, 'read', {
        view: 'payments',
        limit: 40,
        cursor: route.cursor || null,
        filters: { obligationId: route.id },
      });
      if (!current()) return;
      const again = await financeRead(api, 'get', { entity: 'obligation', id: route.id });
      if (!current()) return;
      const stable = validateFinanceRecord(again.record, 'obligation');
      if (!sameVersion(obligation, stable)) throw changed();
      detail(stable, payments, route, focusTitle);
    } catch (error) {
      if (!current() || error.status === 401) return;
      const stale = ['stale_cursor', 'snapshot_changed'].includes(error.code);
      const root = frame(
        error.status === 404
          ? 'Registro no disponible'
          : stale
            ? 'La lista cambió'
            : 'Cartera no está disponible',
        stale
          ? 'Hay cambios desde que abriste esta página. Vuelve al inicio de la lista para no mezclar versiones.'
          : 'No pudimos cargar estos registros. Vuelve a intentarlo.',
      );
      const recovery =
        route.mode === 'detail'
          ? financeHref('obligation', route.id)
          : ['payment', 'reverse'].includes(route.mode)
            ? financeHref('payment', route.id) + (route.mode === 'reverse' ? '/reverse' : '')
            : financeListHref(route, { cursor: '' });
      root.append(
        stale
          ? recovery === location.hash
            ? button(
                'Actualizar lista',
                () => void render({ focusTitle: true }),
                'secondary',
                'retry-read',
              )
            : linkTo('Actualizar lista', recovery, 'secondary')
          : button(
              'Reintentar consulta',
              () => void render({ focusTitle: true }),
              'secondary',
              'retry-read',
            ),
      );
      focus(focusTitle);
    }
  }
  return { handles, render, permissions, leave, reset, pendingNotice };
}
