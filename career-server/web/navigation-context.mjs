let contextSequence = 0;

// Only UI coordinates and stable locators live here. No records, field values or storage.
export function createNavigationContext({ epoch, classify, focusIds = [], maxEntries = 40 }) {
  const allowedFocus = new Set(focusIds);
  const origins = new Map();
  const positions = new Map();
  const frames = new Set();
  const contextId = 'navigation-context-' + ++contextSequence;
  let contextEpoch = epoch(),
    generation = 0,
    cursorFence = -1,
    lastRendered = null,
    refresh = null;
  let controller = null,
    departure = null;

  function invalidate() {
    generation++;
    controller?.abort();
    controller = null;
    for (const frame of frames) cancelAnimationFrame(frame);
    frames.clear();
  }
  function reset() {
    invalidate();
    origins.clear();
    positions.clear();
    lastRendered = refresh = departure = null;
    cursorFence = -1;
    contextEpoch = epoch();
  }
  function currentEpoch() {
    if (contextEpoch !== epoch()) reset();
    return contextEpoch;
  }
  function internal(hash) {
    if (typeof hash !== 'string' || !hash.startsWith('#/') || hash.length > 4096) return null;
    try {
      const route = classify(hash);
      return route?.valid && typeof route.key === 'string' ? route : null;
    } catch {
      return null;
    }
  }
  function boundedSet(map, key, value) {
    map.delete(key);
    map.set(key, value);
    while (map.size > maxEntries) map.delete(map.keys().next().value);
  }
  function captureFocus(root, preferred = null) {
    const active =
      preferred?.id && allowedFocus.has(preferred.id) ? preferred : document.activeElement;
    if (!active || !root.contains(active)) return null;
    if (active.id && allowedFocus.has(active.id)) {
      const selection =
        Number.isInteger(active.selectionStart) && Number.isInteger(active.selectionEnd)
          ? {
              start: active.selectionStart,
              end: active.selectionEnd,
              direction: active.selectionDirection ?? 'none',
            }
          : null;
      return { id: active.id, selection };
    }
    const anchor = active.closest?.('a[href]');
    const href = anchor?.getAttribute('href');
    return internal(href) ? { href } : null;
  }
  function snapshot(root, hash, href = null) {
    const route = internal(hash);
    if (!route) return null;
    const coordinate = (value) =>
      Number.isFinite(value) ? Math.max(0, Math.min(value, 10000000)) : 0;
    return {
      hash,
      key: route.key,
      epoch: currentEpoch(),
      x: coordinate(window.scrollX),
      y: coordinate(window.scrollY),
      focus: href && internal(href) ? { href } : captureFocus(root),
    };
  }
  function markerPresent(root, marker) {
    return Boolean(root.querySelector('[data-navigation-context="' + marker + '"]'));
  }
  function captureOutgoing(root) {
    currentEpoch();
    if (!lastRendered || !markerPresent(root, lastRendered.marker)) return null;
    if (
      lastRendered.generation <= cursorFence &&
      new URLSearchParams(lastRendered.hash.split('?')[1] ?? '').has('cursor')
    )
      return null;
    if (
      departure?.hash === lastRendered.hash &&
      departure.epoch === contextEpoch &&
      location.hash !== lastRendered.hash
    )
      return departure;
    const state = snapshot(root, lastRendered.hash);
    if (state && lastRendered.rememberable) boundedSet(positions, state.hash, state);
    return state;
  }
  function begin(root) {
    const outgoing = captureOutgoing(root);
    invalidate();
    refresh = outgoing?.hash === location.hash && lastRendered?.rememberable ? outgoing : null;
    departure = null;
  }
  function leave(root) {
    captureOutgoing(root);
    invalidate();
    refresh = null;
    departure = null;
  }
  function schedule(root, hash, callback, guard = () => true) {
    const at = currentEpoch(),
      request = generation;
    const frame = requestAnimationFrame(() => {
      frames.delete(frame);
      if (
        at !== epoch() ||
        request !== generation ||
        hash !== location.hash ||
        !root.isConnected ||
        !guard()
      )
        return;
      callback();
    });
    frames.add(frame);
  }
  function focusNode(root, state) {
    let node = null;
    if (state?.id && allowedFocus.has(state.id)) {
      const candidate = document.getElementById(state.id);
      if (candidate && root.contains(candidate)) node = candidate;
    }
    if (!node && state?.href)
      node =
        [...root.querySelectorAll('a[href]')].find((a) => a.getAttribute('href') === state.href) ??
        null;
    if (!node) return false;
    node.focus({ preventScroll: true });
    if (state.selection && typeof node.setSelectionRange === 'function') {
      const limit = typeof node.value === 'string' ? node.value.length : 0;
      try {
        node.setSelectionRange(
          Math.min(state.selection.start, limit),
          Math.min(state.selection.end, limit),
          state.selection.direction,
        );
      } catch {}
    }
    return true;
  }
  function restoreFocus(root, state, guard = () => true) {
    if (!state) return;
    const hash = location.hash;
    schedule(
      root,
      hash,
      () => {
        focusNode(root, state);
      },
      guard,
    );
  }
  function backHref(key, fallback, expectedArrivalHash = null) {
    currentEpoch();
    const state = origins.get(key);
    return state?.epoch === contextEpoch &&
      (!expectedArrivalHash || state.arrivalHash === expectedArrivalHash) &&
      internal(state.hash)?.rememberable
      ? state.hash
      : fallback;
  }
  function rebindOrigin(fromHash, toHash) {
    currentEpoch();
    const from = internal(fromHash),
      to = internal(toHash);
    if (
      fromHash !== location.hash ||
      !from?.promotable ||
      !to?.record ||
      !from.family ||
      from.family !== to.family
    )
      return false;
    const state = origins.get(from.key);
    if (
      !state ||
      state.arrivalHash !== fromHash ||
      state.epoch !== contextEpoch ||
      !internal(state.hash)?.rememberable
    )
      return false;
    boundedSet(origins, to.key, { ...state, arrivalHash: toHash });
    return true;
  }
  function rememberVirtualOrigin(sourceHash, targetHash) {
    currentEpoch();
    const source = internal(sourceHash),
      target = internal(targetHash);
    if (!source?.virtualOrigin || !source.rememberable || !target?.record || !target.acceptsOrigin)
      return false;
    const state = {
      hash: sourceHash,
      key: source.key,
      arrivalHash: targetHash,
      epoch: contextEpoch,
      x: 0,
      y: 0,
      focus: { href: targetHash },
    };
    boundedSet(positions, sourceHash, state);
    boundedSet(origins, target.key, state);
    return true;
  }
  function invalidateCursors(targetHash = location.hash) {
    currentEpoch();
    invalidate();
    cursorFence = generation;
    const clear = (hash) => {
      if (!internal(hash)) return hash;
      const [path, query = ''] = hash.split('?', 2),
        params = new URLSearchParams(query);
      if (!params.has('cursor')) return hash;
      params.delete('cursor');
      return path + (params.size ? '?' + params : '');
    };
    for (const [key, state] of origins) {
      const hash = clear(state.hash);
      if (hash !== state.hash) origins.set(key, { ...state, hash, x: 0, y: 0, focus: null });
    }
    for (const hash of positions.keys()) if (clear(hash) !== hash) positions.delete(hash);
    if (refresh && clear(refresh.hash) !== refresh.hash) refresh = null;
    if (departure && clear(departure.hash) !== departure.hash) departure = null;
    return clear(targetHash);
  }
  function watch(root, guard = () => true) {
    const at = currentEpoch(),
      hash = location.hash,
      route = internal(hash);
    if (!route) return;
    const previous = lastRendered;
    const previousOrigin = previous ? origins.get(previous.key) : null;
    const returning = previous?.hash !== hash && previousOrigin?.hash === hash;
    const state = refresh?.hash === hash ? refresh : returning ? positions.get(hash) : null;
    refresh = null;
    controller?.abort();
    controller = new AbortController();
    const marker = contextId + '-' + generation;
    const markerNode = root.firstElementChild;
    if (markerNode) markerNode.dataset.navigationContext = marker;
    lastRendered = {
      hash,
      key: route.key,
      rememberable: Boolean(route.rememberable),
      marker,
      generation,
    };
    root.addEventListener(
      'click',
      (event) => {
        if (
          event.defaultPrevented ||
          event.button !== 0 ||
          event.metaKey ||
          event.ctrlKey ||
          event.shiftKey ||
          event.altKey
        )
          return;
        if (at !== epoch() || hash !== location.hash || !markerPresent(root, marker) || !guard())
          return;
        const anchor = event.target.closest?.('a[href]');
        if (!anchor || !root.contains(anchor) || anchor.target === '_blank') return;
        const targetHash = anchor.getAttribute('href'),
          target = internal(targetHash);
        if (!route.rememberable || !target?.acceptsOrigin || route.key === target.key) return;
        // Returning to a parent must not turn the child into that parent's origin.
        if (origins.get(route.key)?.hash === targetHash) return;
        const outgoing = snapshot(root, hash, targetHash);
        if (!outgoing) return;
        boundedSet(positions, hash, outgoing);
        boundedSet(origins, target.key, { ...outgoing, arrivalHash: targetHash });
        departure = outgoing;
      },
      { signal: controller.signal },
    );
    if (state?.epoch === at && state.hash === hash) {
      schedule(
        root,
        hash,
        () => {
          if (!markerPresent(root, marker)) return;
          if (!focusNode(root, state.focus))
            root.querySelector('#main-title')?.focus({ preventScroll: true });
          window.scrollTo({ left: state.x, top: state.y, behavior: 'auto' });
        },
        guard,
      );
    }
  }
  return {
    begin,
    watch,
    backHref,
    rebindOrigin,
    rememberVirtualOrigin,
    invalidateCursors,
    captureFocus,
    restoreFocus,
    leave,
    reset,
  };
}
