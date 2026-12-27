const {
  $,
  el,
  attachAddressAutocomplete,
  chevron,
  emptyState,
  fetchJson,
  formatCurrency,
  formatDate,
  formatInteger,
  formatNumber,
  deltaTag,
  lateRegistrationNote,
  mountChrome,
  navigate,
  propertyUrl,
} = window.IR;

const LIMIT = 50;
const VIEW_KEY = 'imovelradar:busca-view';

const TYPE_LABELS = {
  AC: 'Apartamento comercial',
  AP: 'Apartamento',
  BA: 'Barracão',
  BC: 'Barracão comercial',
  CA: 'Casa',
  CC: 'Casa comercial',
  GP: 'Galpão',
  LJ: 'Loja',
  LV: 'Lote vago',
  SL: 'Sala',
  VC: 'Vaga de garagem comercial',
  VR: 'Vaga de garagem residencial',
  VV: 'Vaga de garagem uso misto',
  CS: 'Casa',
  LO: 'Loja / sala',
  GA: 'Garagem',
  TE: 'Terreno',
};

const FILTER_IDS = [
  'city',
  'neighborhood',
  'street',
  'street_number',
  'complement',
  'postal_code',
  'min_value',
  'max_value',
  'min_area',
  'max_area',
  'construction_type',
  'occupation_type',
  'date_from',
  'date_to',
];

const CHIP_LABELS = {
  neighborhood: (v) => v,
  street: (v) => `Rua: ${v}`,
  street_number: (v) => `Nº ${v}`,
  complement: (v) => `Compl.: ${v}`,
  postal_code: (v) => `CEP ${v}`,
  min_value: (v) => `A partir de ${formatCurrency(Number(v))}`,
  max_value: (v) => `Até ${formatCurrency(Number(v))}`,
  min_area: (v) => `≥ ${v} m²`,
  max_area: (v) => `≤ ${v} m²`,
  construction_type: (v) => TYPE_LABELS[v] || v,
  occupation_type: (v) => v.charAt(0) + v.slice(1).toLowerCase(),
  date_from: (v) => `Desde ${formatDate(v)}`,
  date_to: (v) => `Até ${formatDate(v)}`,
};

let currentPage = 0;
let totalResults = 0;
let view = window.localStorage.getItem(VIEW_KEY) === 'cards' ? 'cards' : 'tabela';
let neighborhoodMedians = new Map();
let relaxSuggestion = null;
let lastParsedQuery = null;
let lastSuggestions = [];
let searchSeq = 0;
let isLoading = false;
let hasRenderedResults = false;
let slowLoadingTimer = null;

const filterValues = () =>
  Object.fromEntries(
    FILTER_IDS.map((id) => [id, $(id).value]).filter(([, value]) => value !== '')
  );

const pricePerM2 = (item) =>
  item.built_area_acquired && item.built_area_acquired > 0
    ? item.declared_value / item.built_area_acquired
    : null;

/** How this unit's R$/m² sits against its neighborhood median. */
function neighborhoodDelta(item) {
  const median = neighborhoodMedians.get(item.neighborhood);
  const m2 = pricePerM2(item);
  if (!median || m2 == null) return null;
  return (m2 / median - 1) * 100;
}

/** No lugar do "vs. bairro": contrato da planta quitado tarde traz o preço do
 * lançamento, e compará-lo ao bairro de hoje só mostraria um falso desconto. */
function lateTag(item) {
  const tag = el('span', 'tag', 'Registro tardio');
  tag.title = lateRegistrationNote(item);
  return tag;
}

const addressLabel = (item) =>
  item.street_number ? `${item.street}, ${item.street_number}` : item.street;

/* —— URL <-> formulário ————————————————————————— */

function readUrl() {
  const params = new URLSearchParams(window.location.search);
  FILTER_IDS.forEach((id) => {
    const value = params.get(id);
    if (value !== null) $(id).value = value;
  });
  if (!$('street').value && params.get('q')) {
    $('street').value = params.get('q');
  }
  const sort = params.get('sort');
  if (sort) $('sort').value = sort;
  const page = params.get('page');
  if (page) currentPage = Math.max(0, parseInt(page, 10) - 1);
  return params.get('neighborhood');
}

function writeUrl() {
  const params = new URLSearchParams(filterValues());
  if ($('sort').value !== 'date_desc') params.set('sort', $('sort').value);
  if (currentPage > 0) params.set('page', String(currentPage + 1));
  const query = params.toString();
  window.history.replaceState({}, '', query ? `/busca?${query}` : '/busca');
}

/* —— Filtros ativos ————————————————————————————— */

function applyParsedWithout(droppedKey) {
  const p = lastParsedQuery || {};
  $('street').value = droppedKey === 'street' ? '' : (p.street || '');
  $('street_number').value = droppedKey === 'street_number' ? '' : (p.street_number || '');
  $('complement').value = droppedKey === 'complement' ? '' : (p.complement || '');
  $('postal_code').value = droppedKey === 'postal_code' ? '' : (p.postal_code || '');
  currentPage = 0;
  search();
}

function addChip(box, label, onRemove, title = 'Remover filtro') {
  const chip = el('button', 'chip');
  chip.type = 'button';
  chip.append(document.createTextNode(label), el('span', 'x', '✕'));
  chip.title = title;
  chip.addEventListener('click', onRemove);
  box.appendChild(chip);
}

function renderChips() {
  const box = $('active-filters');
  box.innerHTML = '';
  const values = filterValues();
  const active = Object.entries(values).filter(([id]) => id !== 'city');
  if (!active.length) return;

  // Quando o usuário digitou um endereço composto na barra principal (ex.:
  // "Rua XYZ numero 123 apto 402"), mostramos os componentes que o servidor
  // extraiu como chips separados para permitir remover só o número ou só o
  // complemento em um clique.
  const parsed = lastParsedQuery;
  const hasParsedSplit = Boolean(
    values.street
      && parsed
      && parsed.raw === values.street.trim()
      && (
        (!values.street_number && parsed.street_number)
        || (!values.complement && parsed.complement)
        || (!values.postal_code && parsed.postal_code)
      )
  );

  box.appendChild(el('span', 'label', 'Filtros ativos'));
  active.forEach(([id, value]) => {
    if (id === 'street' && hasParsedSplit) {
      if (parsed.street) {
        addChip(box, CHIP_LABELS.street(parsed.street), () => applyParsedWithout('street'));
      }
      if (!values.street_number && parsed.street_number) {
        addChip(
          box,
          CHIP_LABELS.street_number(parsed.street_number),
          () => applyParsedWithout('street_number'),
          'Remover apenas o número interpretado da busca'
        );
      }
      if (!values.complement && parsed.complement) {
        addChip(
          box,
          CHIP_LABELS.complement(parsed.complement),
          () => applyParsedWithout('complement'),
          'Remover apenas o complemento interpretado da busca'
        );
      }
      if (!values.postal_code && parsed.postal_code) {
        addChip(
          box,
          CHIP_LABELS.postal_code(parsed.postal_code),
          () => applyParsedWithout('postal_code'),
          'Remover apenas o CEP interpretado da busca'
        );
      }
      return;
    }

    addChip(box, (CHIP_LABELS[id] || ((v) => v))(value), () => {
      $(id).value = '';
      currentPage = 0;
      search();
    });
  });

  const clear = el('button', 'link-button', 'Limpar tudo');
  clear.type = 'button';
  clear.addEventListener('click', () => {
    active.forEach(([id]) => {
      $(id).value = '';
    });
    currentPage = 0;
    search();
  });
  box.appendChild(clear);
}

function applySuggestion(suggestion) {
  if (suggestion.kind === 'postal_code' && suggestion.postal_code) {
    $('street').value = '';
    $('street_number').value = '';
    $('postal_code').value = suggestion.postal_code;
  } else if (suggestion.kind === 'address' || suggestion.kind === 'nearby_number') {
    $('street').value = suggestion.street || '';
    $('street_number').value = suggestion.street_number || '';
    $('postal_code').value = '';
  } else {
    $('street').value = suggestion.street || '';
    $('street_number').value = '';
    $('postal_code').value = '';
  }
  currentPage = 0;
  search();
}

function renderSearchNotice() {
  const notice = $('search-notice');
  notice.innerHTML = '';
  if (lastParsedQuery?.used_fallback === 'fuzzy_street' && lastParsedQuery.matched_street) {
    notice.appendChild(
      document.createTextNode(
        `Sem quitações exatas para "${lastParsedQuery.raw || $('street').value}" — exibindo resultados para `
      )
    );
    notice.appendChild(el('strong', null, lastParsedQuery.matched_street));
    notice.appendChild(document.createTextNode('.'));
    if (lastSuggestions.length) {
      notice.appendChild(document.createTextNode(' Outras ruas parecidas: '));
      lastSuggestions.slice(0, 3).forEach((s, idx) => {
        if (idx > 0) notice.appendChild(document.createTextNode(' · '));
        const btn = el('button', 'link-button', s.label);
        btn.type = 'button';
        btn.addEventListener('click', () => applySuggestion(s));
        notice.appendChild(btn);
      });
    }
    notice.hidden = false;
    return;
  }
  notice.hidden = true;
}

/* —— Sem resultados ————————————————————————————— */

/* Narrowest filter first: dropping it is the widest single step back. */
const RELAX_ORDER = [
  'complement',
  'street_number',
  'postal_code',
  'street',
  'min_value',
  'max_value',
  'min_area',
  'max_area',
  'date_from',
  'date_to',
  'occupation_type',
  'construction_type',
  'neighborhood',
];

const chipLabel = (id, value) => (CHIP_LABELS[id] || ((v) => v))(value);

/** Which single filter, once dropped, actually brings results back. Probing
    beats guessing: an escape hatch that lands on another empty screen is
    worse than none, so the suggestion carries its own count as proof. */
async function findRelaxable() {
  const active = filterValues();
  const candidates = RELAX_ORDER.filter((id) => active[id]).slice(0, 4);

  const totals = await Promise.all(
    candidates.map((id) => {
      const params = { ...active, limit: 1 };
      delete params[id];
      return fetchJson('/transactions', params)
        .then((data) => data.total)
        .catch(() => 0);
    })
  );

  let best = null;
  candidates.forEach((id, index) => {
    if (totals[index] > 0 && (!best || totals[index] > best.total)) {
      best = { id, total: totals[index] };
    }
  });
  return best;
}

/** A "no results" screen with no next move ends the session. */
function buildEmptyState() {
  const active = filterValues();
  const applied = Object.keys(active).filter((id) => id !== 'city');
  const actions = [];

  if (lastSuggestions.length) {
    lastSuggestions.slice(0, 4).forEach((s) => {
      const countText = s.transaction_count
        ? ` · ${formatInteger(s.transaction_count)} ${s.transaction_count === 1 ? 'quitação' : 'quitações'}`
        : '';
      const label =
        s.kind === 'nearby_number'
          ? `Nº ${s.street_number}${countText}`
          : s.kind === 'street'
            ? `Ver toda a ${s.street}${countText}`
            : `Buscar ${s.label}${countText}`;
      actions.push({
        label,
        onClick: () => applySuggestion(s),
      });
    });
  } else if (relaxSuggestion && active[relaxSuggestion.id]) {
    const { id, total } = relaxSuggestion;
    actions.push({
      label: `Remover "${chipLabel(id, active[id])}" · ${formatInteger(total)} quitações`,
      onClick: () => {
        $(id).value = '';
        currentPage = 0;
        search();
      },
    });
  }

  if (applied.length > 1) {
    actions.push({
      label: 'Limpar filtros',
      onClick: () => {
        applied.forEach((id) => {
          $(id).value = '';
        });
        currentPage = 0;
        search();
      },
    });
  }

  actions.push({
    label: 'Ver ranking de bairros',
    href: active.city ? `/bairro?city=${encodeURIComponent(active.city)}` : '/bairro',
  });

  const hasNearby = lastSuggestions.some((s) => s.kind === 'nearby_number');
  const hint = hasNearby
    ? 'Encontramos quitações nesta rua, mas nenhuma registrada neste número exato. Veja a rua inteira ou números vizinhos abaixo.'
    : 'A base só tem ITBI quitado: um endereço sem venda registrada na janela não '
      + 'aparece — o que não é o mesmo que não existir.';

  return emptyState('Nenhuma quitação com esses filtros.', hint, actions);
}

/* —— Carregamento (skeletons + progresso) ———————— */

const SKELETON_WIDTHS = [
  ['74%', '46%', '68%', '76px'],
  ['86%', '38%', '56%', '64px'],
  ['64%', '52%', '74%', '82px'],
  ['80%', '42%', '62%', '70px'],
  ['70%', '50%', '66%', '76px'],
  ['88%', '36%', '58%', '64px'],
  ['68%', '48%', '72%', '78px'],
  ['78%', '40%', '60%', '72px'],
];

function skeletonBar(width, extraClass = '') {
  const bar = el('span', `skeleton-bar ${extraClass}`.trim());
  bar.style.width = width;
  return bar;
}

function renderTableSkeleton(rows = 8) {
  const tbody = $('results-body');
  tbody.innerHTML = '';

  for (let i = 0; i < rows; i += 1) {
    const [addrW, subW, neighW, tagW] = SKELETON_WIDTHS[i % SKELETON_WIDTHS.length];
    const row = el('tr', 'skeleton-row');
    row.setAttribute('aria-hidden', 'true');

    const dateTd = el('td', 'numeric');
    dateTd.appendChild(skeletonBar('68px'));
    row.appendChild(dateTd);

    const addrTd = el('td');
    const stack = el('div', 'skeleton-stack');
    stack.append(skeletonBar(addrW), skeletonBar(subW, 'sm'));
    addrTd.appendChild(stack);
    row.appendChild(addrTd);

    const neighTd = el('td');
    neighTd.appendChild(skeletonBar(neighW));
    row.appendChild(neighTd);

    const typeTd = el('td');
    typeTd.appendChild(skeletonBar(tagW, 'pill'));
    row.appendChild(typeTd);

    const areaTd = el('td', 'numeric');
    areaTd.appendChild(skeletonBar('44px'));
    row.appendChild(areaTd);

    const valTd = el('td', 'numeric');
    valTd.appendChild(skeletonBar('88px'));
    row.appendChild(valTd);

    const corrTd = el('td', 'numeric');
    corrTd.appendChild(skeletonBar('88px'));
    row.appendChild(corrTd);

    const m2Td = el('td', 'numeric');
    m2Td.appendChild(skeletonBar('72px'));
    row.appendChild(m2Td);

    const deltaTd = el('td', 'numeric');
    deltaTd.appendChild(skeletonBar('58px', 'pill'));
    row.appendChild(deltaTd);

    tbody.appendChild(row);
  }
}

function renderCardsSkeleton(count = 6) {
  const grid = $('cards-view');
  grid.innerHTML = '';

  for (let i = 0; i < count; i += 1) {
    const [addrW, subW] = SKELETON_WIDTHS[i % SKELETON_WIDTHS.length];
    const card = el('div', 'result-card skeleton-card');
    card.setAttribute('aria-hidden', 'true');

    const top = el('div', 'result-card-top');
    top.append(skeletonBar('82px', 'pill'), skeletonBar('68px', 'sm'));

    const head = el('div', 'skeleton-stack');
    head.append(skeletonBar(addrW), skeletonBar(subW, 'sm'));

    const foot = el('div', 'result-card-foot');
    foot.append(skeletonBar('54px', 'sm'), skeletonBar('78px', 'sm'));
    const push = el('span', 'push');
    push.appendChild(skeletonBar('56px', 'pill'));
    foot.appendChild(push);

    card.append(top, head, skeletonBar('52%', 'lg'), skeletonBar('36%', 'sm'), foot);
    grid.appendChild(card);
  }
}

function loadingSubtitle() {
  const filters = filterValues();
  if (filters.street) return `Procurando por "${filters.street.trim()}" na base de ITBI`;
  if (filters.neighborhood) return `Consultando quitações em ${filters.neighborhood}`;
  if (filters.city) return `Consultando quitações em ${window.IR.cityLabel(filters.city)}`;
  return 'Consultando registros de ITBI quitado';
}

function setLoading(loading) {
  isLoading = loading;
  const countEl = $('results-count');
  const searchBtn = $('search');
  const stage = $('results-stage');
  const overlay = $('results-loading-overlay');
  const tools = $('results-tools');

  if (slowLoadingTimer) {
    window.clearTimeout(slowLoadingTimer);
    slowLoadingTimer = null;
  }

  stage.classList.toggle('is-loading', loading);
  stage.setAttribute('aria-busy', String(loading));
  overlay.hidden = !loading;
  tools.classList.toggle('is-loading', loading);
  $('sort').disabled = loading;
  $('table-view').setAttribute('aria-busy', String(loading));
  $('cards-view').setAttribute('aria-busy', String(loading));
  $('table-loading-bar').hidden = !loading;
  $('cards-loading-bar').hidden = !(loading && view === 'cards');

  if (loading) {
    const subtitle = loadingSubtitle();
    $('loading-subtitle').textContent = subtitle;
    slowLoadingTimer = window.setTimeout(() => {
      if (isLoading) {
        $('loading-subtitle').textContent =
          'Ainda consultando a base de ITBI, só mais um instante…';
      }
    }, 2500);

    countEl.classList.add('is-loading');
    countEl.innerHTML = '';
    countEl.append(el('span', 'spinner'), document.createTextNode('Buscando quitações…'));
    $('results-scope').textContent = `${subtitle}…`;

    searchBtn.disabled = true;
    searchBtn.innerHTML = '';
    searchBtn.append(el('span', 'btn-spinner'), document.createTextNode('Buscando…'));

    $('page-info').textContent = 'Carregando página…';
    $('prev').disabled = true;
    $('next').disabled = true;

    if (!hasRenderedResults) {
      renderTableSkeleton();
      renderCardsSkeleton();
    }
  } else {
    countEl.classList.remove('is-loading');
    searchBtn.disabled = false;
    searchBtn.textContent = 'Buscar';
  }
}

/* —— Renderização ————————————————————————————— */

function renderTable(items) {
  const tbody = $('results-body');
  tbody.innerHTML = '';

  if (!items.length) {
    const row = el('tr');
    const cell = el('td');
    cell.colSpan = 9;
    cell.appendChild(buildEmptyState());
    row.appendChild(cell);
    tbody.appendChild(row);
    return;
  }

  items.forEach((item) => {
    const row = el('tr', 'clickable');
    row.title = item.complement
      ? `Ver histórico de ${item.complement}`
      : 'Ver histórico do imóvel';

    row.appendChild(el('td', 'numeric', formatDate(item.settlement_date)));

    const address = el('td');
    address.append(
      el('div', 'cell-title', addressLabel(item)),
      el('div', 'cell-sub', item.complement || '—')
    );
    row.appendChild(address);

    row.appendChild(el('td', null, item.neighborhood));

    const type = el('td');
    type.appendChild(
      el('span', 'tag', TYPE_LABELS[item.construction_type] || item.construction_type || '—')
    );
    row.appendChild(type);

    row.appendChild(el('td', 'numeric', formatNumber(item.built_area_acquired)));

    row.appendChild(el('td', 'numeric strong', formatCurrency(item.declared_value)));

    // Coluna própria, e não sub-linha do valor declarado: numa busca recente a
    // correção é de 0,2% e some ao lado do nominal, enquanto numa quitação de
    // 2008 ela quase triplica o número. Em coluna, os dois se comparam de
    // relance em qualquer das duas situações. Traço quando o mês da quitação
    // não tem índice publicado — nunca o nominal repetido no lugar.
    row.appendChild(
      el(
        'td',
        'numeric',
        item.declared_value_corrected != null
          ? formatCurrency(item.declared_value_corrected)
          : '—'
      )
    );

    row.appendChild(el('td', 'numeric', formatCurrency(pricePerM2(item))));

    const delta = el('td', 'numeric');
    delta.appendChild(item.late_registration ? lateTag(item) : deltaTag(neighborhoodDelta(item)));
    row.appendChild(delta);

    row.addEventListener('click', (event) => navigate(event, propertyUrl(item)));
    tbody.appendChild(row);
  });
}

function renderCards(items) {
  const grid = $('cards-view');
  grid.innerHTML = '';

  if (!items.length) {
    grid.appendChild(buildEmptyState());
    return;
  }

  items.forEach((item) => {
    const card = el('button', 'result-card');
    card.type = 'button';

    const top = el('div', 'result-card-top');
    top.append(
      el('span', 'tag', TYPE_LABELS[item.construction_type] || item.construction_type || '—'),
      el('span', 'small tabular', formatDate(item.settlement_date))
    );

    const head = el('div');
    head.append(
      el('div', 'result-card-address', addressLabel(item)),
      el('div', 'small', `${item.complement || 'sem complemento'} · ${item.neighborhood}`)
    );

    const foot = el('div', 'result-card-foot');
    foot.append(
      el('span', null, `${formatNumber(item.built_area_acquired)} m²`),
      el('span', null, `${formatCurrency(pricePerM2(item))}/m²`)
    );
    const push = el('span', 'push');
    push.appendChild(item.late_registration ? lateTag(item) : deltaTag(neighborhoodDelta(item)));
    foot.appendChild(push);

    card.append(top, head, el('div', 'result-card-value', formatCurrency(item.declared_value)));
    if (item.declared_value_corrected != null) {
      card.append(el('div', 'small', `${formatCurrency(item.declared_value_corrected)} hoje`));
    }
    card.append(foot);
    card.addEventListener('click', (event) => navigate(event, propertyUrl(item)));
    grid.appendChild(card);
  });
}

function applyView() {
  $('table-view').hidden = view !== 'tabela';
  $('cards-view').hidden = view !== 'cards';
  $('cards-loading-bar').hidden = !(isLoading && view === 'cards');
  $('view-table').setAttribute('aria-pressed', String(view === 'tabela'));
  $('view-cards').setAttribute('aria-pressed', String(view === 'cards'));
}

function renderScope(data) {
  $('results-count').textContent =
    totalResults === 1 ? '1 quitação' : `${formatInteger(totalResults)} quitações`;

  const filters = filterValues();
  const parts = [];
  if (filters.city) parts.push(window.IR.cityLabel(filters.city));
  if (filters.neighborhood) parts.push(filters.neighborhood);
  const sortLabel = $('sort').selectedOptions[0]?.textContent.toLowerCase();
  parts.push(`ordenado por ${sortLabel}`);
  if (data.items.length) {
    const dates = data.items.map((i) => i.settlement_date);
    parts.push(`${formatDate(dates[dates.length - 1])} – ${formatDate(dates[0])}`);
  }
  const corrigidoAte = data.correction_reference
    ? new Date(`${data.correction_reference}T00:00:00`).toLocaleDateString('pt-BR', {
        month: 'short',
        year: 'numeric',
      })
    : null;
  // O cabeçalho da coluna carrega o índice e o mês; a linha de escopo repete
  // porque a visão de cards não tem cabeçalho nenhum.
  $('th-corrigido').textContent = corrigidoAte ? `IPCA · ${corrigidoAte}` : '';
  if (corrigidoAte) {
    parts.push(`valores "hoje" corrigidos pelo IPCA até ${corrigidoAte}`);
  }
  $('results-scope').textContent = parts.join(' · ');
}

/* —— Dados ————————————————————————————————— */

async function loadNeighborhoods(city, selected) {
  const select = $('neighborhood');
  select.innerHTML = '<option value="">Todos os bairros</option>';
  if (!city) return;

  const neighborhoods = await fetchJson('/neighborhoods', { city }).catch(() => []);
  neighborhoods.sort((a, b) => a.localeCompare(b, 'pt-BR')).forEach((name) => {
    const option = el('option', null, name);
    option.value = name;
    select.appendChild(option);
  });
  if (selected) select.value = selected;
}

async function loadNeighborhoodMedians(city) {
  const ranking = await fetchJson('/stats/neighborhoods', {
    city,
    months: 12,
    limit: 500,
    min_transactions: 3,
  }).catch(() => ({ items: [] }));

  neighborhoodMedians = new Map(
    ranking.items
      .filter((i) => i.median_price_per_m2 != null)
      .map((i) => [i.neighborhood, i.median_price_per_m2])
  );
}

async function search() {
  const seq = ++searchSeq;
  writeUrl();
  renderChips();
  setLoading(true);

  try {
    const data = await fetchJson('/transactions', {
      ...filterValues(),
      sort: $('sort').value,
      limit: LIMIT,
      offset: currentPage * LIMIT,
    });
    if (seq !== searchSeq) return;
    totalResults = data.total;
    lastParsedQuery = data.parsed_query || null;
    lastSuggestions = data.suggestions || [];
    relaxSuggestion =
      data.total === 0 && !lastSuggestions.length ? await findRelaxable() : null;
    if (seq !== searchSeq) return;
    hasRenderedResults = true;
    setLoading(false);
    renderChips();
    renderSearchNotice();
    renderScope(data);
    renderTable(data.items);
    renderCards(data.items);
    $('page-info').textContent = `Página ${currentPage + 1} de ${Math.max(
      1,
      Math.ceil(totalResults / LIMIT)
    )}`;
    $('prev').disabled = currentPage === 0;
    $('next').disabled = (currentPage + 1) * LIMIT >= totalResults;
  } catch (error) {
    if (seq !== searchSeq) return;
    hasRenderedResults = false;
    setLoading(false);
    lastParsedQuery = null;
    lastSuggestions = [];
    renderSearchNotice();
    $('results-count').textContent = 'Erro ao buscar';
    $('results-scope').textContent = error.message;
    $('results-body').innerHTML = '';
    $('cards-view').innerHTML = '';
  }
}

async function init() {
  document.querySelectorAll('.select-wrap').forEach((wrap) => wrap.appendChild(chevron()));
  applyView();
  setLoading(true);

  const defaultCity = await mountChrome('busca');

  const cities = await fetchJson('/cities').catch(() => []);
  cities.forEach((city) => {
    const option = el('option', null, window.IR.cityLabel(city));
    option.value = city;
    $('city').appendChild(option);
  });
  if (defaultCity && cities.includes(defaultCity)) $('city').value = defaultCity;

  const wantedNeighborhood = readUrl();
  await loadNeighborhoods($('city').value, wantedNeighborhood);
  await loadNeighborhoodMedians($('city').value);

  applyView();

  attachAddressAutocomplete($('street'), {
    getCity: () => $('city').value,
    onSelect: (item) => applySuggestion(item),
  });

  $('filter-form').addEventListener('submit', (event) => {
    event.preventDefault();
    currentPage = 0;
    search();
  });

  $('city').addEventListener('change', async () => {
    window.IR.setCity($('city').value);
    currentPage = 0;
    await loadNeighborhoods($('city').value);
    await loadNeighborhoodMedians($('city').value);
    search();
  });

  $('neighborhood').addEventListener('change', () => {
    currentPage = 0;
    search();
  });

  $('sort').addEventListener('change', () => {
    currentPage = 0;
    search();
  });

  $('toggle-advanced').addEventListener('click', () => {
    const advanced = $('advanced');
    advanced.hidden = !advanced.hidden;
    $('toggle-advanced').textContent = advanced.hidden ? 'Mais filtros' : 'Menos filtros';
    $('toggle-advanced').setAttribute('aria-expanded', String(!advanced.hidden));
  });

  $('view-table').addEventListener('click', () => {
    view = 'tabela';
    window.localStorage.setItem(VIEW_KEY, view);
    applyView();
  });

  $('view-cards').addEventListener('click', () => {
    view = 'cards';
    window.localStorage.setItem(VIEW_KEY, view);
    applyView();
  });

  $('prev').addEventListener('click', () => {
    if (currentPage > 0) {
      currentPage -= 1;
      search();
    }
  });

  $('next').addEventListener('click', () => {
    if ((currentPage + 1) * LIMIT < totalResults) {
      currentPage += 1;
      search();
    }
  });

  // Advanced block starts open when a deep link already uses one of its fields.
  const advancedIds = FILTER_IDS.filter(
    (id) => !['city', 'neighborhood', 'street'].includes(id)
  );
  if (advancedIds.some((id) => $(id).value !== '')) {
    $('toggle-advanced').click();
  }

  search();
}

init();
