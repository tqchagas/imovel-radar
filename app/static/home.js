const {
  $,
  el,
  attachAddressAutocomplete,
  fetchJson,
  formatCurrency,
  formatDate,
  formatInteger,
  deltaTag,
  mountChrome,
} = window.IR;

function linkTo(href, label) {
  const link = el('a', 'small', label);
  link.href = href;
  return link;
}

function goToSearch(paramsObj) {
  const params = new URLSearchParams();
  Object.entries(paramsObj).forEach(([key, value]) => {
    if (value) params.set(key, value);
  });
  const query = params.toString();
  window.location.assign(query ? `/busca?${query}` : '/busca');
}

function renderRanking(city, ranking) {
  const list = $('rank-list');
  list.innerHTML = '';

  if (!ranking.items.length) {
    list.append(
      el('p', 'small', 'Sem quitações suficientes nos últimos 12 meses.'),
      linkTo('/enviar', 'Enviar um CSV de ITBI →')
    );
    return;
  }

  ranking.items.slice(0, 5).forEach((item, index) => {
    const row = el('button', 'rank-row');
    row.type = 'button';

    const grow = el('div', 'grow');
    grow.append(
      el('div', 'name', item.neighborhood),
      el('div', 'sub', `${formatInteger(item.transaction_count)} quitações`)
    );

    row.append(
      el('span', 'pos', String(index + 1)),
      grow,
      el('div', 'm2', formatCurrency(item.median_price_per_m2)),
      deltaTag(item.delta_pct)
    );

    row.addEventListener('click', () => {
      window.location.assign(window.IR.neighborhoodUrl(city, item.neighborhood));
    });
    list.appendChild(row);
  });
}

function renderOverview(overview) {
  $('stat-transactions').textContent = formatInteger(overview.transaction_count);
  $('stat-neighborhoods').textContent = formatInteger(overview.neighborhood_count);
  if (overview.city) {
    const city = window.IR.cityLabel(overview.city);
    $('stat-neighborhoods-label').textContent = `bairros de ${city} cobertos`;
    $('stat-city-meta').textContent = `Base municipal de ${city}`;
  }

  const years = $('stat-years');
  years.textContent = '';
  if (overview.year_from && overview.year_to) {
    if (overview.year_from === overview.year_to) {
      years.textContent = String(overview.year_from);
    } else {
      years.append(
        document.createTextNode(String(overview.year_from)),
        el('span', 'dim', '—'),
        document.createTextNode(String(overview.year_to))
      );
    }
  } else {
    years.textContent = '—';
  }

  // The claim is "real settled deals"; the date of the last one is the proof.
  const freshness = $('data-freshness');
  if (overview.last_settlement_date) {
    freshness.hidden = false;
    freshness.textContent =
      `Última quitação registrada na base: ${formatDate(overview.last_settlement_date)}.`;
  }

  const browse = $('browse-link');
  if (overview.transaction_count) {
    browse.textContent = `navegue pelas ${formatInteger(overview.transaction_count)} quitações`;
  }
}

async function init() {
  // Legacy deep links (/?street=X) belong to the search screen now.
  if (window.location.search) {
    window.location.replace(`/busca${window.location.search}`);
    return;
  }

  const city = await mountChrome('home');

  attachAddressAutocomplete($('hero-query'), {
    getCity: () => city,
    onSelect: (item) => {
      if (item.kind === 'postal_code' && item.postal_code) {
        goToSearch({ city, postal_code: item.postal_code });
      } else {
        goToSearch({
          city,
          street: item.street || item.label,
          street_number: item.street_number || '',
        });
      }
    },
  });

  $('hero-form').addEventListener('submit', (event) => {
    event.preventDefault();
    const raw = $('hero-query').value.trim();
    goToSearch({ city, street: raw });
  });

  try {
    const [overview, ranking] = await Promise.all([
      fetchJson('/stats/overview', { city }),
      fetchJson('/stats/neighborhoods', { city, months: 12, limit: 5 }),
    ]);
    renderOverview(overview);
    renderRanking(city, ranking);
    if (overview.neighborhood_count) {
      $('all-neighborhoods').textContent =
        `Ver todos os ${formatInteger(overview.neighborhood_count)} bairros →`;
    }
  } catch (error) {
    $('rank-list').innerHTML = '';
    $('rank-list').appendChild(el('p', 'small', `Falha ao carregar: ${error.message}`));
  }
}

init();
