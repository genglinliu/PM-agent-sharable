// Exercise both chart renderers and controls without network or model calls.
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
class Element {
  constructor(tag) {this.tagName = tag; this.children = []; this.attributes = {}; this.clientWidth = 360; this.isConnected = true; this._text = '';}
  append(...items) {this.children.push(...items);}
  replaceChildren(...items) {this.children = items;}
  setAttribute(name, value) {this.attributes[name] = String(value);}
  get textContent() {return this._text + this.children.map(child => child.textContent).join('');}
  set textContent(value) {this._text = String(value); this.children = [];}
  getBoundingClientRect() {return {left: 0, width: 360};}
}
const node = (tag, text, cls) => {const el = new Element(tag); el.className = cls; if (text !== undefined) el.textContent = text; return el;};
const flatten = el => [el, ...el.children.flatMap(flatten)];
let renders = 0;
const context = vm.createContext({document: {createElementNS: (_, tag) => new Element(tag), querySelector: () => null},
  node, window: {addEventListener() {}}, requestAnimationFrame() {}, state: {run: 'offline', now: Date.parse('2026-11-05T17:30:00Z') / 1000},
  financeMoney: value => '$' + Number(value).toFixed(2), financeSignature: '', renderFinance: () => renders++});
vm.runInContext(fs.readFileSync(process.argv[2], 'utf8'), context);
context.rows = [
  {bar_date: '2026-11-04', as_of: '2026-11-04T21:00:00Z', open: '99', high: '102', low: '98', price: '100', volume: 50},
  {bar_date: '2026-11-05', as_of: '2026-11-05T16:00:00Z', open: '101', high: '105', low: '100', price: '104', volume: 75}];
vm.runInContext("financeRange = '3M'; financeChartType = 'candlestick'", context);
context.host = new Element('div');
vm.runInContext("drawMarketChart(host, rows, 'IBM')", context);
assert.equal(flatten(context.host).filter(el => el.attributes['data-bar-date']).length, 2);
assert.ok(context.host.textContent.includes('2 trading days'));
context.finance = {feed: {configured_symbols: ['IBM'], provider: 'offline', status: 'ready', errors: []},
  quotes: [], missing_symbols: [], instruments: {groups: []}};
const section = vm.runInContext('renderFinanceMarket(finance)', context);
const lineButton = flatten(section).find(el => el.tagName === 'button' && el.textContent === 'Line');
assert.equal(lineButton.attributes['aria-pressed'], 'false');
lineButton.onclick(); assert.equal(renders, 1);
vm.runInContext("drawMarketChart(host, rows, 'IBM')", context);
let all = flatten(context.host);
assert.equal(all.filter(el => el.attributes['data-bar-date']).length, 0);
assert.equal(all.filter(el => el.attributes['data-series'] === 'daily-close').length, 1);
assert.equal(all.filter(el => el.tagName === 'rect').length, 2); // Both volume bars remain.
const svg = all.find(el => el.tagName === 'svg');
assert.ok(svg.attributes['aria-label'].includes('daily line chart'));
svg.onkeydown({key: 'ArrowLeft', preventDefault() {}});
assert.ok(context.host.textContent.includes('2026-11-04  O'));
svg.onpointerleave();
assert.ok(context.host.textContent.includes('2026-11-05  O'));
flatten(section).find(el => el.tagName === 'button' && el.textContent === '1M').onclick();
assert.equal(vm.runInContext('financeChartType', context), 'line');
for (const data of [[], [context.rows[0]], [{...context.rows[0], open: '100', low: '100', high: '100'}]]) {
  context.input = data;
  vm.runInContext("drawMarketChart(host, input, 'IBM')", context);
  for (const el of flatten(context.host)) for (const value of Object.values(el.attributes)) assert.ok(!/NaN|Infinity/.test(value), value);
}
const nextSection = vm.runInContext('renderFinanceMarket(finance)', context);
flatten(nextSection).find(el => el.tagName === 'button' && el.textContent === 'Candlestick').onclick();
vm.runInContext("drawMarketChart(host, rows, 'IBM')", context);
assert.equal(flatten(context.host).filter(el => el.attributes['data-bar-date']).length, 2);
// 1D and 1W are viewing ranges, both using actual 15-minute observations.
context.intraday = ['2026-10-29', '2026-10-30', '2026-11-02', '2026-11-03', '2026-11-04', '2026-11-05'].flatMap(day => [
  {...context.rows[0], bar_date: day, bar_start_at: day + 'T14:30:00Z', interval: '15m', bar_complete: true},
  {...context.rows[1], bar_date: day, bar_start_at: day + 'T14:45:00Z', interval: '15m', bar_complete: false}]);
const rangeSection = vm.runInContext('renderFinanceMarket(finance)', context);
flatten(rangeSection).find(el => el.tagName === 'button' && el.textContent === '1D').onclick();
assert.equal(vm.runInContext('financeBarInterval()', context), '15m');
vm.runInContext("drawMarketChart(host, intraday, 'IBM')", context);
assert.equal(flatten(context.host).filter(el => el.attributes['data-bar-start']).length, 2);
assert.ok(context.host.textContent.includes('09:45 ET · 15m'));
flatten(rangeSection).find(el => el.tagName === 'button' && el.textContent === '1W').onclick();
vm.runInContext("drawMarketChart(host, intraday, 'IBM')", context);
assert.equal(flatten(context.host).filter(el => el.attributes['data-bar-start']).length, 10);
assert.ok(context.host.textContent.includes('10 15-minute bars'));
flatten(rangeSection).find(el => el.tagName === 'button' && el.textContent === 'Line').onclick();
vm.runInContext("drawMarketChart(host, intraday, 'IBM')", context);
assert.ok(flatten(context.host).some(el => el.attributes['data-series'] === '15-minute-close'));
assert.ok(flatten(context.host).some(el => el.attributes['aria-label']?.includes('15-minute line chart')));
flatten(rangeSection).find(el => el.tagName === 'button' && el.textContent === '1M').onclick();
assert.equal(vm.runInContext('financeBarInterval()', context), '1d');
assert.equal(vm.runInContext('financeChartType', context), 'line');
console.log('Passed: candle/line selection, daily history, 1D/1W 15-minute ranges, session filtering, volume and keyboard inspection.');
