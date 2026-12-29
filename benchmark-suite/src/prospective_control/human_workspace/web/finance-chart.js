// Public OHLCV chart with range-specific daily and 15-minute observations. It never requests a third-party script or market API.
let financeSymbol = 'SPY', financeRange = '1D', financeChartType = 'line', financeChartRun = null;
const financeHistory = new Map(), financeRequests = new Map();
const financePercent = value => `${value >= 0 ? '+' : ''}${value.toFixed(2)}%`;

function marketSelect(symbol) {
  financeSymbol = symbol;
  financeSignature = '';
  renderFinance();
  document.querySelector('.market-chart-panel')?.scrollIntoView({block: 'start', behavior: 'smooth'});
}

function marketSvg(tag, attributes = {}) {
  const el = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [name, value] of Object.entries(attributes)) el.setAttribute(name, String(value));
  return el;
}

function marketBarDate(row) {
  return row.bar_date || new Intl.DateTimeFormat('en-CA', {timeZone: 'America/New_York'}).format(new Date(row.as_of));
}

const financeBarInterval = () => ['1D', '1W'].includes(financeRange) ? '15m' : '1d';
const marketTime = row => new Intl.DateTimeFormat('en-GB', {timeZone: 'America/New_York', hour: '2-digit', minute: '2-digit', hourCycle: 'h23'}).format(new Date(row.bar_start_at || row.as_of));

function marketRangeRows(history) {
  const valid = history.filter(r => ['open', 'high', 'low', 'price'].every(key => r[key] !== null && r[key] !== undefined && Number.isFinite(Number(r[key]))));
  if (financeBarInterval() === '15m') {
    const sessions = [...new Set(valid.map(marketBarDate))];
    const dates = new Set(sessions.slice(financeRange === '1D' ? -1 : -5));
    return valid.filter(row => dates.has(marketBarDate(row)));
  }
  const days = {'1M': 31, '3M': 93, '6M': 186, '1Y': 366}[financeRange];
  const end = valid.length ? Date.parse(marketBarDate(valid.at(-1))) : 0;
  return valid.filter(row => Date.parse(marketBarDate(row)) >= end - days * 86400000);
}

function drawMarketChart(host, history, symbol) {
  host.replaceChildren();
  const intraday = financeBarInterval() === '15m', period = intraday ? '15-minute' : 'daily';
  const rows = marketRangeRows(history);
  if (!rows.length) {
    host.append(node('p', intraday ? '15-minute data is not available yet. Refresh sources to collect actual intraday prices.' : 'No OHLCV observations available for this period.', 'market-empty'));
    return;
  }
  const last = rows.at(-1), first = rows[0];
  const change = (Number(last.price) / Number(first.open) - 1) * 100;
  const summary = node('div', undefined, 'market-period-change ' + (change >= 0 ? 'market-up' : 'market-down'));
  summary.append(node('strong', financePercent(change)), node('span', ` over ${financeRange} · ${rows.length} ${intraday ? '15-minute bars' : 'trading days'}`));
  host.append(summary);
  const detail = node('div', undefined, 'market-ohlc');
  detail.setAttribute('aria-live', 'polite');
  host.append(detail);
  const width = Math.max(280, host.clientWidth || 600), height = 300;
  const left = 3, right = width - 54, top = 16, bottom = 212, volumeTop = 235, volumeBottom = 271;
  const lineChart = financeChartType === 'line';
  const highs = rows.map(r => Number(lineChart ? r.price : r.high)), lows = rows.map(r => Number(lineChart ? r.price : r.low));
  const low = Math.min(...lows), high = Math.max(...highs), margin = (high - low || high * .01 || 1) * .07;
  const y = value => bottom - (Number(value) - low + margin) / (high - low + 2 * margin) * (bottom - top);
  const step = (right - left) / rows.length, x = i => left + (i + .5) * step;
  const maxVolume = Math.max(1, ...rows.map(r => Number(r.volume) || 0));
  const svg = marketSvg('svg', {viewBox: `0 0 ${width} ${height}`, role: 'img',
    'aria-label': `${symbol} ${period} ${financeChartType} chart, ${financeRange}, ${rows.length} observations`, tabindex: '0'});
  const description = marketSvg('desc');
  description.textContent = (lineChart ? `The line connects ${period} closing reference prices; the current period may be incomplete. ` :
    'Green candles close at or above the open; orange candles close below. Wicks show the interval high and low. ') +
    'Bars show volume. Touch or point to inspect, or use left and right arrow keys.';
  svg.append(description);
  for (let i = 0; i < 4; i++) {
    const price = low + (high - low) * i / 3, at = y(price);
    svg.append(marketSvg('line', {x1: left, y1: at, x2: right, y2: at, stroke: '#edf0ee', 'stroke-dasharray': '3 5'}));
    const label = marketSvg('text', {x: right + 8, y: at + 4, fill: '#7b8580', 'font-size': 10});
    label.textContent = Number(price).toLocaleString('en-US', {maximumFractionDigits: 2});
    svg.append(label);
  }
  rows.forEach((row, i) => {
    const up = Number(row.price) >= Number(row.open), color = up ? '#00a86b' : '#f05b36';
    const bodyWidth = Math.max(1, Math.min(10, step * .65));
    if (!lineChart) {
      svg.append(marketSvg('line', {x1: x(i), x2: x(i), y1: y(row.high), y2: y(row.low), stroke: color, 'stroke-width': 1}));
      svg.append(marketSvg('rect', {'data-bar-date': marketBarDate(row), 'data-bar-start': row.bar_start_at || marketBarDate(row),
        x: x(i) - bodyWidth / 2, y: Math.min(y(row.open), y(row.price)),
        width: bodyWidth, height: Math.max(1, Math.abs(y(row.open) - y(row.price))), fill: color, rx: .4}));
    }
    const volumeHeight = (Number(row.volume) || 0) / maxVolume * (volumeBottom - volumeTop);
    svg.append(marketSvg('rect', {x: x(i) - bodyWidth / 2, y: volumeBottom - volumeHeight,
      width: bodyWidth, height: volumeHeight, fill: color, opacity: .23}));
  });
  if (lineChart) {
    const color = change >= 0 ? '#00a86b' : '#f05b36';
    const points = rows.map((row, i) => `${i ? 'L' : 'M'} ${x(i)} ${y(row.price)}`).join(' ');
    svg.append(marketSvg('path', {d: points, fill: 'none', stroke: color, 'stroke-width': 2,
      'stroke-linejoin': 'round', 'stroke-linecap': 'round', 'data-series': `${period}-close`}));
    svg.append(marketSvg('circle', {cx: x(rows.length - 1), cy: y(last.price), r: 3, fill: color}));
  }
  for (const i of [...new Set([0, Math.floor((rows.length - 1) / 2), rows.length - 1])]) {
    const label = marketSvg('text', {x: x(i), y: 292, fill: '#7b8580', 'font-size': 10,
      'text-anchor': i === 0 ? 'start' : i === rows.length - 1 ? 'end' : 'middle'});
    label.textContent = intraday && financeRange === '1D' ? marketTime(rows[i]) : marketBarDate(rows[i]).slice(5);
    svg.append(label);
  }
  const cursor = marketSvg('line', {y1: top, y2: volumeBottom, stroke: '#263b31', 'stroke-dasharray': '3 3', opacity: 0});
  svg.append(cursor);
  let selected = rows.length - 1;
  const inspect = index => {
    selected = Math.max(0, Math.min(rows.length - 1, index));
    const row = rows[selected];
    cursor.setAttribute('x1', x(selected)); cursor.setAttribute('x2', x(selected)); cursor.setAttribute('opacity', 1);
    const panel = host.closest?.('.market-chart-panel');
    if (panel) {panel.querySelector('.market-main-price').textContent = financeMoney(row.price); panel.querySelector('.market-price-date').textContent = `${marketBarDate(row)}${intraday ? ' ' + marketTime(row) + ' ET · 15-minute bars' : ' · Daily reference'}`;}
    detail.textContent = `${marketBarDate(row)}${intraday ? ' ' + marketTime(row) + ' ET · 15m' + (row.bar_complete ? '' : ' (in progress)') : ''}  O ${financeMoney(row.open)}  H ${financeMoney(row.high)}  L ${financeMoney(row.low)}  C ${financeMoney(row.price)} · Vol ${Number(row.volume || 0).toLocaleString('en-US')}`;
  };
  svg.onpointermove = event => {
    const rect = svg.getBoundingClientRect();
    inspect(Math.floor(((event.clientX - rect.left) * width / rect.width - left) / step));
  };
  svg.onpointerleave = () => {inspect(rows.length - 1); cursor.setAttribute('opacity', 0);};
  svg.onkeydown = event => {
    if (['ArrowLeft', 'ArrowRight'].includes(event.key)) {
      event.preventDefault(); inspect(selected + (event.key === 'ArrowLeft' ? -1 : 1));
    }
  };
  inspect(rows.length - 1); cursor.setAttribute('opacity', 0);
  host.append(svg);
  host.append(node('small', `${intraday ? '15-minute OHLCV · Regular session 09:30–16:00 ET' : 'Daily OHLCV'} · New York trading dates · Reference prices`, 'market-chart-caption'));
}

function renderFinanceMarket(finance) {
  if (financeChartRun !== state.run) {
    financeChartRun = state.run;
    financeHistory.clear(); financeRequests.clear();
    if (!finance.feed.configured_symbols.includes(financeSymbol)) financeSymbol = finance.feed.configured_symbols[0];
  }
  const section = node('section', undefined, 'market-workspace');
  const layout = node('div', undefined, 'market-layout'), chart = node('div', undefined, 'market-chart-panel');
  const quote = finance.quotes.find(row => row.symbol === financeSymbol);
  const member = finance.instruments?.groups?.flatMap(group => group.members).find(row => row.symbol === financeSymbol);
  const heading = node('div', undefined, 'market-instrument-heading');
  heading.append(node('span', financeSymbol.slice(0, 1), 'market-avatar'));
  const name = node('div');
  name.append(node('span', financeSymbol, 'market-symbol'), node('h2', member?.name || quote?.name || financeSymbol));
  heading.append(name); chart.append(heading);
  chart.append(node('div', quote ? financeMoney(quote.price) : '—', 'market-main-price'));
  chart.append(node('p', quote ? `${quote.price_kind.replaceAll('_', ' ')} · ${new Date(quote.as_of).toLocaleString()}` : 'Waiting for an obtained price', 'market-price-date'));
  const ranges = node('div', undefined, 'market-ranges');
  for (const range of ['1D', '1W', '1M', '3M', '6M', '1Y']) {
    const button = node('button', range, range === financeRange ? 'selected' : '');
    button.type = 'button'; button.setAttribute('aria-pressed', String(range === financeRange));
    button.onclick = () => {financeRange = range; financeSignature = ''; renderFinance();};
    ranges.append(button);
  }
  const types = node('div', undefined, 'market-chart-types');
  types.setAttribute('role', 'group'); types.setAttribute('aria-label', 'Chart style');
  for (const [type, label] of [['candlestick', 'Candlestick'], ['line', 'Line']]) {
    const button = node('button', label, type === financeChartType ? 'selected' : '');
    button.type = 'button'; button.setAttribute('aria-pressed', String(type === financeChartType));
    button.onclick = () => {financeChartType = type; financeSignature = ''; renderFinance();};
    types.append(button);
  }
  ranges.append(types);
  ranges.append(node('span', financeBarInterval() === '15m' ? '15m intervals' : 'Daily intervals', 'market-interval-label'));
  const host = node('div', undefined, 'market-canvas'); chart.append(host); chart.append(ranges);
  const key = `${state.run}:${financeSymbol}:${financeBarInterval()}:${finance.feed.last_success_at || ''}:${quote?.quote_id || 'missing'}`;
  const draw = records => {if (host.isConnected) drawMarketChart(host, records, quote?.symbol || financeSymbol);};
  // Defer drawing until the host has a real responsive width.
  requestAnimationFrame(() => {
    if (financeHistory.has(key)) draw(financeHistory.get(key));
    else {
      host.append(node('p', 'Loading market prices…', 'market-empty'));
      if (!financeRequests.has(key)) financeRequests.set(key, api('finance/history?symbol=' + encodeURIComponent(financeSymbol) + '&interval=' + financeBarInterval())
        .then(result => {financeHistory.set(key, result.records); return result.records;})
        .finally(() => financeRequests.delete(key)));
      financeRequests.get(key).then(draw).catch(e => {
        if (host.isConnected) {host.replaceChildren(node('p', e.message, 'finance-error'));}
      });
    }
  });
  const coverage = finance.coverage?.find(row => row.symbol === financeSymbol);
  if (coverage) chart.append(node('p', `${coverage.records} daily observations · ${coverage.first_date} — ${coverage.last_date}`, 'market-coverage'));
  layout.append(chart);

  const watchlist = node('div', undefined, 'market-watchlist');
  const groups = finance.instruments?.groups?.length ? finance.instruments.groups : [{title: 'Market', members: finance.feed.configured_symbols.map(symbol => ({symbol}))}];
  for (const group of groups) {
    watchlist.append(node('h3', group.title));
    for (const item of group.members) {
      const current = finance.quotes.find(row => row.symbol === item.symbol);
      const button = node('button', undefined, 'market-watch-item' + (item.symbol === financeSymbol ? ' selected' : ''));
      button.type = 'button'; button.setAttribute('aria-label', `View ${item.symbol} chart`);
      const label = node('span', undefined, 'market-watch-name');
      label.append(node('strong', item.symbol), node('small', item.name || current?.name || item.symbol));
      const numbers = node('span', undefined, 'market-watch-numbers');
      numbers.append(node('strong', current ? financeMoney(current.price) : 'Unavailable'));
      if (current?.previous_close) {
        const change = (Number(current.price) / Number(current.previous_close) - 1) * 100;
        numbers.append(node('small', financePercent(change), change >= 0 ? 'market-up' : 'market-down'));
      }
      button.append(label, numbers); button.onclick = () => marketSelect(item.symbol);
      watchlist.append(button);
    }
  }
  if (finance.instruments?.selection) {
    const selection = finance.instruments.selection;
    const source = node('a', `Market-cap snapshot · ${selection.as_of_date}`);
    source.href = selection.source_url; source.target = '_blank'; source.rel = 'noopener noreferrer';
    watchlist.append(source);
  }
  layout.append(watchlist); section.append(layout);
  const source = node('div', undefined, 'market-source-status');
  source.append(node('span', `${finance.feed.provider} · ${finance.feed.status} · ${financeBarInterval() === '15m' ? '15-minute regular-session chart' : 'Daily reference chart'}`));
  for (const item of finance.feed.errors || []) source.append(node('span', `${item.source}: ${item.error}`, 'finance-error'));
  if (finance.missing_symbols.length) source.append(node('span', 'Unavailable: ' + finance.missing_symbols.join(', ')));
  section.append(source);
  return section;
}

window.addEventListener('resize', () => {
  if (nativeApp === 'Brokerage') {financeSignature = ''; renderFinance();}
});
