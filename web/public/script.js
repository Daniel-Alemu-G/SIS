(function () {
  const links = Array.from(document.querySelectorAll('.methodology-nav a[href^="#"]'));
  const sections = links
    .map((link) => document.getElementById(link.getAttribute('href').slice(1)))
    .filter(Boolean);

  if (!links.length || !sections.length) return;

  function setActive(id) {
    links.forEach((link) => {
      const active = link.getAttribute('href') === '#' + id;
      link.classList.toggle('is-active', active);
      if (active) {
        link.setAttribute('aria-current', 'true');
      } else {
        link.removeAttribute('aria-current');
      }
    });
  }

  function updateFromScroll() {
    const marker = Math.min(160, window.innerHeight * 0.25);
    let current = sections[0];

    for (const section of sections) {
      if (section.getBoundingClientRect().top <= marker) current = section;
    }

    if (window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 2) {
      current = sections[sections.length - 1];
    }

    setActive(current.id);
  }

  let ticking = false;
  function onScroll() {
    if (ticking) return;
    ticking = true;
    window.requestAnimationFrame(() => {
      updateFromScroll();
      ticking = false;
    });
  }

  const hash = window.location.hash.slice(1);
  if (hash && sections.some((section) => section.id === hash)) {
    setActive(hash);
  } else {
    updateFromScroll();
  }

  window.addEventListener('scroll', onScroll, { passive: true });
  window.addEventListener('resize', onScroll);
  window.addEventListener('hashchange', () => {
    const next = window.location.hash.slice(1);
    if (next && sections.some((section) => section.id === next)) setActive(next);
  });
})();

(function () {
  const container = document.getElementById('hero-map');
  if (!container || !window.maplibregl) return;

  const addisCenter = [38.7578, 9.032];

  fetch('https://tiles.openfreemap.org/styles/positron')
    .then((response) => (response.ok ? response.json() : Promise.reject(new Error('style fetch failed'))))
    .then((style) => {
      style.layers = (style.layers || []).filter((layer) => layer.type !== 'symbol');
      delete style.glyphs;

      const map = new maplibregl.Map({
        container,
        style,
        center: addisCenter,
        zoom: 11.3,
        pitch: 0,
        bearing: 0,
        interactive: false,
        attributionControl: false,
        renderWorldCopies: false,
      });

      map.on('load', () => container.classList.add('is-loaded'));
    })
    .catch(() => {
      // Without the style (offline) the hero keeps its plain teal background.
    });
})();
