/** A non-interactive fading background follows the existing aria-current state. */
export function createNavigationHalo(panel, navigation) {
  const halo = document.createElement('span');
  halo.className = 'ui-navigation-halo';
  halo.setAttribute('aria-hidden', 'true');
  navigation.prepend(halo);
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  let animation = null,
    last = null;
  function align(animate = true) {
    const selected = navigation.querySelector('a[aria-current="page"]:not([hidden])');
    if (!selected || panel.hidden || panel.getClientRects().length === 0) {
      animation?.cancel();
      halo.hidden = true;
      return;
    }
    const bounds = selected.getBoundingClientRect(),
      nav = navigation.getBoundingClientRect();
    if (!bounds.width || !bounds.height) {
      halo.hidden = true;
      return;
    }
    const from = getComputedStyle(halo).transform,
      height = halo.getBoundingClientRect().height;
    const next = `translate(${bounds.left - nav.left}px,${bounds.top - nav.top}px)`;
    animation?.cancel();
    halo.hidden = false;
    halo.style.transform = next;
    halo.style.height = bounds.height + 'px';
    halo.style.width = bounds.width + 'px';
    navigation.dataset.haloReady = 'true';
    if (animate && !reduced.matches && last && last !== selected && from !== 'none') {
      const previousTop = new DOMMatrixReadOnly(from).m42,
        distance = Math.abs(bounds.top - nav.top - previousTop);
      // Distant sections cross-fade in place; adjacent selections retain a short spatial cue.
      animation =
        distance > bounds.height * 2
          ? halo.animate([{ opacity: 0.3 }, { opacity: 1 }], { duration: 120, easing: 'ease-out' })
          : halo.animate(
              [
                { transform: from, height: height + 'px' },
                { transform: next, height: bounds.height + 'px' },
              ],
              { duration: 160, easing: 'cubic-bezier(.2,.8,.2,1)' },
            );
    }
    last = selected;
  }
  const mutation = new MutationObserver((records) => {
    if (records.some((record) => record.target !== halo)) align();
  });
  mutation.observe(navigation, {
    subtree: true,
    attributes: true,
    attributeFilter: ['aria-current', 'hidden'],
  });
  mutation.observe(panel, { attributes: true, attributeFilter: ['hidden', 'data-open'] });
  const resize = new ResizeObserver(() => align(false));
  resize.observe(navigation);
  const reduceChanged = () => align(false);
  reduced.addEventListener('change', reduceChanged);
  document.fonts.ready.then(() => align(false));
  return {
    align,
    dispose() {
      mutation.disconnect();
      resize.disconnect();
      reduced.removeEventListener('change', reduceChanged);
      animation?.cancel();
      halo.remove();
      delete navigation.dataset.haloReady;
    },
  };
}
