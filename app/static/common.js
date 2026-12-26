/* Shared chrome, formatters and cross-page state for ImovelRadar.
   Wrapped in an IIFE: page scripts destructure these names from window.IR,
   and top-level `const`s here would collide with those declarations. */

(() => {
const API_BASE = window.location.origin;
const COMPARE_KEY = 'imovelradar:comparar';
const COMPARE_LIMIT = 3;
const CITY_KEY = 'imovelradar:cidade';

const $ = (id) => document.getElementById(id);

const el = (tag, className, text) => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
};

const formatCurrency = (value, digits = 0) =>
  value == null || Number.isNaN(value)
    ? '—'
    : new Intl.NumberFormat('pt-BR', {
        style: 'currency',
        currency: 'BRL',
        maximumFractionDigits: digits,
      }).format(value);

const formatCompactCurrency = (value) => {
  if (value == null || Number.isNaN(value)) return '—';
  if (value >= 1e6) return `R$ ${formatNumber(value / 1e6, 2)} mi`;
  if (value >= 1e5) return `R$ ${formatNumber(value / 1e3, 0)} mil`;
  return formatCurrency(value);
};

const formatDate = (value) =>
  value ? new Intl.DateTimeFormat('pt-BR').format(new Date(`${value}T12:00:00`)) : '—';

const formatNumber = (value, digits = 2) =>
  value != null && !Number.isNaN(value)
    ? new Intl.NumberFormat('pt-BR', { maximumFractionDigits: digits }).format(value)
    : '—';

const formatInteger = (value) => formatNumber(value, 0);

const formatPct = (value, digits = 1) => {
  if (value == null || Number.isNaN(value)) return '—';
  // Minus sign (U+2212) reads better than the hyphen next to tabular digits.
  const sign = value > 0 ? '+' : value < 0 ? '−' : '';
  return `${sign}${formatNumber(Math.abs(value), digits)}%`;
};

const cityLabel = (city) =>
  (city || '')
    .replace(/_/g, ' ')
    .replace(/\b\w/g, (c) => c.toUpperCase())
    .trim();

async function fetchJson(path, params = {}) {
  const url = new URL(path, API_BASE);
  Object.entries(params).forEach(([key, value]) => {
    if (value !== '' && value !== null && value !== undefined) {
      url.searchParams.set(key, String(value));
    }
  });
  const response = await fetch(url);
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.detail || `Erro ${response.status}`);
  }
  return response.json();
}

/** Delta pill: sálvia when up, terracota when down, dash when unknown. */
function deltaTag(pct) {
  if (pct == null || Number.isNaN(pct)) return el('span', 'dash', '—');
  const tag = el('span', 'tag tag-delta', formatPct(pct));
  tag.classList.add(pct >= 0 ? 'tag-salvia' : 'tag-terracota');
  return tag;
}

/** Empty state that points somewhere: a screen with nothing to do ends the
    session, so every "no results" carries the next move. */
function emptyState(title, hint, actions = []) {
  const box = el('div', 'empty-state');
  box.appendChild(el('p', 'empty-title', title));
  if (hint) box.appendChild(el('p', 'empty-hint', hint));
  if (actions.length) {
    const row = el('div', 'empty-actions');
    actions.forEach((action, index) => {
      const cls = index === 0 ? 'btn btn-sm' : 'btn btn-secondary btn-sm';
      if (action.href) {
        const link = el('a', cls, action.label);
        link.href = action.href;
        row.appendChild(link);
      } else {
        const button = el('button', cls, action.label);
        button.type = 'button';
        button.addEventListener('click', action.onClick);
        row.appendChild(button);
      }
    });
    box.appendChild(row);
  }
  return box;
}

/* —— Cidade corrente ————————————————————————————— */

const getCity = () => window.localStorage.getItem(CITY_KEY) || '';

const setCity = (city) => {
  if (city) window.localStorage.setItem(CITY_KEY, city);
  else window.localStorage.removeItem(CITY_KEY);
};

async function resolveCity() {
  const stored = getCity();
  if (stored) return stored;
  const cities = await fetchJson('/cities').catch(() => []);
  if (cities.length) {
    setCity(cities[0]);
    return cities[0];
  }
  return '';
}

/* —— Comparativo (só no cliente) ————————————————————— */

const compareKeyOf = (item) =>
  [item.city, item.street, item.street_number || '', item.complement || ''].join('|');

function readCompare() {
  try {
    const parsed = JSON.parse(window.localStorage.getItem(COMPARE_KEY) || '[]');
    return Array.isArray(parsed) ? parsed.slice(0, COMPARE_LIMIT) : [];
  } catch {
    return [];
  }
}

function writeCompare(items) {
  window.localStorage.setItem(COMPARE_KEY, JSON.stringify(items.slice(0, COMPARE_LIMIT)));
}

/** Returns 'added' | 'duplicate' | 'full'. */
function addToCompare(item) {
  const items = readCompare();
  if (items.some((i) => compareKeyOf(i) === compareKeyOf(item))) return 'duplicate';
  if (items.length >= COMPARE_LIMIT) return 'full';
  writeCompare([...items, item]);
  return 'added';
}

function removeFromCompare(key) {
  writeCompare(readCompare().filter((i) => compareKeyOf(i) !== key));
}

/* —— Chrome ————————————————————————————————— */

const NAV_ITEMS = [
  { id: 'home', href: '/', label: 'Início' },
  { id: 'busca', href: '/busca', label: 'Busca' },
  { id: 'bairro', href: '/bairro', label: 'Bairros' },
  { id: 'curiosidades', href: '/curiosidades', label: 'Curiosidades' },
  { id: 'oportunidades', href: '/oportunidades', label: 'Oportunidades' },
  { id: 'garimpo', href: '/garimpo', label: 'Garimpo' },
  { id: 'flip', href: '/flip', label: 'Flip' },
  { id: 'comparar', href: '/comparar', label: 'Comparar' },
];

function buildTopbar(active) {
  const bar = el('div', 'topbar');
  const inner = el('div', 'topbar-inner');

  const brand = el('a', 'brand');
  brand.href = '/';
  const mark = el('span', 'brand-mark');
  mark.appendChild(el('i'));
  brand.append(mark, el('span', 'brand-name', 'ImovelRadar'));

  const nav = el('nav', 'nav');
  NAV_ITEMS.forEach((item) => {
    const link = el('a', item.subtle ? 'subtle' : null, item.label);
    link.href = item.href;
    if (item.id === active) link.setAttribute('aria-current', 'page');
    // An open comparison is unfinished work: showing how many of the three
    // slots are taken is what brings the user back to the screen.
    if (item.id === 'comparar') {
      const count = readCompare().length;
      if (count) {
        link.appendChild(el('span', 'nav-count', `${count}/${COMPARE_LIMIT}`));
        link.title = `${count} de ${COMPARE_LIMIT} unidades no comparativo`;
      }
    }
    nav.appendChild(link);
  });

  const pill = el('div', 'city-pill');
  pill.id = 'city-pill';
  pill.append(el('i'), el('span', null, 'Carregando…'));

  inner.append(brand, nav, pill);
  bar.appendChild(inner);
  return bar;
}

const sourceNote = (city) =>
  `Dados de ITBI quitado publicados pela Prefeitura${
    city ? ` de ${cityLabel(city)}` : ''
  }. Valores declarados pelas partes; não constituem avaliação.`;

function buildFooter() {
  const footer = el('footer', 'site-footer');
  const disclaimer = el('span', 'disclaimer', sourceNote(''));
  disclaimer.id = 'source-note';
  footer.append(el('span', 'brand-name', 'ImovelRadar'), disclaimer);
  const api = el('a', 'api-link', 'API pública');
  api.href = '/docs';
  footer.appendChild(api);
  return footer;
}

/** Injects header + footer and fills the city pill. */
async function mountChrome(active) {
  document.body.prepend(buildTopbar(active));
  document.body.appendChild(buildFooter());

  const city = await resolveCity();
  const pill = $('city-pill');
  if (pill) {
    pill.lastChild.textContent = city ? cityLabel(city) : 'Sem dados carregados';
  }
  const note = $('source-note');
  if (note) note.textContent = sourceNote(city);
  return city;
}

const chevron = (size = 15) => {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('class', 'chevron');
  svg.setAttribute('width', String(size));
  svg.setAttribute('height', String(size));
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('stroke', 'currentColor');
  svg.setAttribute('stroke-width', '2.75');
  svg.setAttribute('stroke-linecap', 'round');
  const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
  path.setAttribute('d', 'm6 9 6 6 6-6');
  svg.appendChild(path);
  return svg;
};

/** Same-tab navigation avoids popup blockers; Ctrl/Cmd+click still opens a tab. */
function navigate(event, url) {
  if (event.metaKey || event.ctrlKey || event.button === 1) {
    window.open(url, '_blank', 'noopener,noreferrer');
    return;
  }
  window.location.assign(url);
}

const propertyUrl = (item) => {
  const city = slugify(item.city);
  const street = slugify(item.street);
  if (!city || !street) return '/imovel';
  const number = slugify(item.street_number);
  const unit = slugify(item.complement);
  if (number && unit) return `/imovel/${city}/${street}/${number}/${unit}/`;
  if (number) return `/imovel/${city}/${street}/${number}/`;
  if (unit) return `/imovel/${city}/${street}/-/${unit}/`;
  return `/imovel/${city}/${street}/`;
};

const parsePropertyPath = (pathname) => {
  const match = String(pathname || '').match(
    /^\/imovel\/([^/]+)\/([^/]+)(?:\/([^/]+))?(?:\/([^/]+))?\/?$/
  );
  if (!match) return null;
  const number = match[3] && match[3] !== '-' ? match[3] : '';
  return {
    city: unslugCity(match[1]),
    street: match[2],
    street_number: number,
    complement: match[4] || '',
  };
};

const slugify = (value) =>
  String(value || '')
    .normalize('NFKD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .replace(/[_\s]+/g, '-')
    .replace(/[^a-z0-9-]/g, '')
    .replace(/-{2,}/g, '-')
    .replace(/^-|-$/g, '');

const unslugCity = (slug) => String(slug || '').replace(/-/g, '_');

const neighborhoodUrl = (city, name, extra = {}) => {
  const path = `/bairro/${slugify(city)}/${slugify(name)}/`;
  const params = new URLSearchParams();
  if (extra.months && extra.months !== 12) params.set('months', String(extra.months));
  const query = params.toString();
  return query ? `${path}?${query}` : path;
};

/** Por que a quitação ficou fora das estatísticas, com o quanto se tem certeza. */
function lateRegistrationNote(item) {
  const certainty =
    item.late_registration_confidence === 'alta'
      ? 'Confiança alta: o preço fica abaixo tanto do lançamento quanto das revendas do prédio naquele ano.'
      : 'Confiança média: só uma dessas referências (lançamento ou revendas do prédio) existe para comparar.';
  return (
    'Primeira quitação da unidade anos depois do lançamento do prédio, por um preço de ' +
    'lançamento: provavelmente contrato da planta registrado tarde. Fica fora das ' +
    `estatísticas. ${certainty}`
  );
}

async function resolveNeighborhood(city, slug) {
  if (!city || !slug) return '';
  const names = await fetchJson('/neighborhoods', { city }).catch(() => []);
  return names.find((name) => slugify(name) === slug) || '';
}

const SUGGEST_KIND_LABELS = {
  address: 'Endereço',
  street: 'Rua',
  postal_code: 'CEP',
  fuzzy_street: 'Sugestão',
  nearby_number: 'Vizinho',
};

/** Autocomplete de rua, número e CEP ligado ao endpoint `/search/suggest`. */
function attachAddressAutocomplete(input, { getCity, onSelect }) {
  if (!input || !input.parentElement) return null;
  const host = input.parentElement;
  const listId = `${input.id || 'search'}-suggestions`;
  const list = el('div', 'autocomplete-list');
  list.id = listId;
  list.setAttribute('role', 'listbox');
  list.hidden = true;
  host.appendChild(list);

  input.setAttribute('role', 'combobox');
  input.setAttribute('aria-autocomplete', 'list');
  input.setAttribute('aria-controls', listId);
  input.setAttribute('aria-expanded', 'false');
  input.setAttribute('autocomplete', 'off');

  let items = [];
  let activeIndex = -1;
  let timer = null;
  let reqSeq = 0;

  function close() {
    items = [];
    activeIndex = -1;
    list.hidden = true;
    list.innerHTML = '';
    input.setAttribute('aria-expanded', 'false');
    input.removeAttribute('aria-activedescendant');
  }

  function highlight(index) {
    activeIndex = index;
    const nodes = list.querySelectorAll('.autocomplete-item');
    nodes.forEach((node, idx) => {
      const active = idx === activeIndex;
      node.classList.toggle('is-active', active);
      node.setAttribute('aria-selected', String(active));
    });
    if (activeIndex >= 0 && nodes[activeIndex]) {
      input.setAttribute('aria-activedescendant', nodes[activeIndex].id);
      nodes[activeIndex].scrollIntoView({ block: 'nearest' });
    } else {
      input.removeAttribute('aria-activedescendant');
    }
  }

  function choose(item) {
    close();
    if (typeof onSelect === 'function') onSelect(item);
  }

  function render(suggestions) {
    items = suggestions || [];
    activeIndex = -1;
    list.innerHTML = '';
    if (!items.length) {
      close();
      return;
    }
    items.forEach((item, index) => {
      const option = el('button', 'autocomplete-item');
      option.type = 'button';
      option.id = `${listId}-opt-${index}`;
      option.setAttribute('role', 'option');
      option.setAttribute('aria-selected', 'false');

      const main = el('span', 'autocomplete-main');
      main.appendChild(el('span', 'autocomplete-title', item.label));
      const meta = [];
      if (item.neighborhood) meta.push(item.neighborhood);
      if (item.transaction_count) {
        meta.push(
          item.transaction_count === 1
            ? '1 quitação'
            : `${formatInteger(item.transaction_count)} quitações`
        );
      }
      if (meta.length) main.appendChild(el('span', 'autocomplete-sub', meta.join(' · ')));

      option.append(
        main,
        el('span', 'autocomplete-badge', SUGGEST_KIND_LABELS[item.kind] || 'Endereço')
      );

      option.addEventListener('mousedown', (event) => {
        event.preventDefault();
        choose(item);
      });
      list.appendChild(option);
    });
    list.hidden = false;
    input.setAttribute('aria-expanded', 'true');
  }

  async function queryNow() {
    const q = input.value.trim();
    if (q.length < 2) {
      close();
      return;
    }
    const seq = ++reqSeq;
    const city = typeof getCity === 'function' ? getCity() : '';
    try {
      const data = await fetchJson('/search/suggest', { q, city, limit: 8 });
      if (seq !== reqSeq || document.activeElement !== input) return;
      render(data.items || []);
    } catch {
      if (seq === reqSeq) close();
    }
  }

  input.addEventListener('input', () => {
    window.clearTimeout(timer);
    if (input.value.trim().length < 2) {
      close();
      return;
    }
    timer = window.setTimeout(queryNow, 180);
  });

  input.addEventListener('keydown', (event) => {
    if (list.hidden || !items.length) return;
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      highlight(activeIndex < items.length - 1 ? activeIndex + 1 : 0);
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      highlight(activeIndex > 0 ? activeIndex - 1 : items.length - 1);
    } else if (event.key === 'Enter' && activeIndex >= 0) {
      event.preventDefault();
      choose(items[activeIndex]);
    } else if (event.key === 'Escape') {
      close();
    }
  });

  input.addEventListener('blur', () => {
    window.setTimeout(close, 120);
  });

  return { close };
}

window.IR = {
  API_BASE,
  lateRegistrationNote,
  COMPARE_LIMIT,
  $,
  el,
  chevron,
  emptyState,
  fetchJson,
  formatCurrency,
  formatCompactCurrency,
  formatDate,
  formatNumber,
  formatInteger,
  formatPct,
  cityLabel,
  deltaTag,
  getCity,
  setCity,
  resolveCity,
  mountChrome,
  navigate,
  propertyUrl,
  parsePropertyPath,
  slugify,
  unslugCity,
  neighborhoodUrl,
  resolveNeighborhood,
  attachAddressAutocomplete,
  compareKeyOf,
  readCompare,
  writeCompare,
  addToCompare,
  removeFromCompare,
};
})();
