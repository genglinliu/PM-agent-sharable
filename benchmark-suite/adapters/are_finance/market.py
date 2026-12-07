"""Read-only provider transport and time-filtered market observations."""
import copy
import json
import math
import threading
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlencode
from urllib.parse import quote as urlquote
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from .ledger import content_hash


def iso(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat()


def epoch(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp()


def daily_bars(payload, provider, received_at):
    symbol = payload.get('Meta Data', {}).get('2. Symbol')
    series = payload.get('Time Series (Daily)', {})
    if not symbol or not series:
        raise ValueError('Provider returned no daily prices; check API entitlement or request quota')
    rows = []
    for day, values in sorted(series.items()):
        close_at = datetime.fromisoformat(day + 'T16:00:00').replace(tzinfo=ZoneInfo('America/New_York')).timestamp()
        rows.append({'symbol': symbol, 'price': values['4. close'], 'open': values['1. open'],
            'high': values['2. high'], 'low': values['3. low'], 'volume': values['5. volume'],
            'as_of': iso(min(close_at, received_at)), 'available_at': iso(received_at),
            'received_at': iso(received_at), 'provider': provider, 'feed': 'daily',
            'currency': 'USD', 'price_kind': 'daily_close' if close_at <= received_at else 'daily_in_progress',
            'bar_date': day, 'delay_seconds': None,
            'bar_complete': close_at <= received_at})
    return rows


def fed_events(body, received_at):
    root = ET.fromstring(body)
    rows = []
    for item in root.findall('./channel/item'):
        url, published = item.findtext('link'), item.findtext('pubDate')
        if not url or not published:
            continue
        rows.append({'event_id': content_hash({'url': url}), 'title': item.findtext('title') or '',
            'summary': item.findtext('description') or '', 'url': url, 'provider': 'Federal Reserve',
            'published_at': iso(parsedate_to_datetime(published).timestamp()),
            'available_at': iso(received_at), 'received_at': iso(received_at), 'symbols': []})
    return rows


def yahoo_daily_bars(payload, symbol, received_at):
    """Normalize public daily OHLCV without treating a daily close as a live quote."""
    results = payload.get('chart', {}).get('result') or []
    if len(results) != 1:
        raise ValueError('Provider returned no chart data')
    result = results[0]
    meta = result['meta']
    if meta['symbol'].upper() != symbol or meta.get('currency') != 'USD':
        raise ValueError('Unexpected symbol or currency in market data')
    values = result['indicators']['quote'][0]
    adjusted = result['indicators'].get('adjclose', [{}])[0].get('adjclose', [])
    rows = []
    for i, stamp in enumerate(result.get('timestamp', [])):
        close = values['close'][i]
        if close is None:
            continue
        day = datetime.fromtimestamp(stamp, ZoneInfo('America/New_York')).date().isoformat()
        end = datetime.fromisoformat(day + 'T16:00:00').replace(tzinfo=ZoneInfo('America/New_York')).timestamp()
        def price(value):
            return format(value, '.4f') if value is not None else None
        rows.append({'symbol': symbol, 'name': meta.get('longName') or meta.get('shortName') or symbol,
            'price': price(close), 'open': price(values['open'][i]), 'high': price(values['high'][i]),
            'low': price(values['low'][i]), 'volume': values['volume'][i],
            'adjusted_close': price(adjusted[i]) if i < len(adjusted) else None,
            'bar_date': day, 'bar_start_at': iso(stamp),
            'as_of': iso(min(end, received_at)), 'available_at': iso(received_at), 'received_at': iso(received_at),
            'provider': 'yahoo_chart', 'feed': 'daily', 'currency': 'USD',
            'price_kind': 'daily_close' if end <= received_at else 'daily_in_progress',
            'bar_complete': end <= received_at, 'delay_seconds': None,
            'timestamp_basis': 'conservative_16h_New_York_daily_reference'})
    if not rows:
        raise ValueError('Provider returned no valid daily prices')
    return rows


def yahoo_intraday_bars(payload, symbol, received_at):
    """Normalize obtained regular-session 15-minute bars; never synthesize prices."""
    results = payload.get('chart', {}).get('result') or []
    if len(results) != 1:
        raise ValueError('Provider returned no intraday chart data')
    result = results[0]
    meta = result['meta']
    if (meta['symbol'].upper() != symbol or meta.get('currency') != 'USD'
            or meta.get('dataGranularity', '15m') != '15m'):
        raise ValueError('Unexpected intraday symbol, currency or interval')
    values = result['indicators']['quote'][0]
    bars = {}
    for i, stamp in enumerate(result.get('timestamp', [])):
        start = int(stamp) // 900 * 900
        local = datetime.fromtimestamp(start, ZoneInfo('America/New_York'))
        if local.weekday() >= 5 or not 570 <= local.hour * 60 + local.minute < 960 or start > received_at:
            continue
        prices = {key: values[key][i] for key in ('open', 'high', 'low', 'close')}
        if any(value is None or not math.isfinite(value) for value in prices.values()):
            continue
        previous = bars.get(start)
        bars[start] = {'symbol': symbol, 'bar_date': local.date().isoformat(),
            'bar_start_at': iso(start), 'interval': '15m',
            'open': format(prices['open'], '.4f'), 'high': format(prices['high'], '.4f'),
            'low': format(prices['low'], '.4f'), 'price': format(prices['close'], '.4f'),
            'volume': values['volume'][i], 'as_of': iso(min(start + 900, received_at)),
            'available_at': iso(received_at), 'received_at': iso(received_at),
            'provider': 'yahoo_chart', 'feed': '15m', 'currency': 'USD',
            'price_kind': 'intraday_close' if start + 900 <= received_at else 'intraday_in_progress',
            'bar_complete': start + 900 <= received_at, 'delay_seconds': None}
        if previous:
            # A trailing live tick can share the last bucket and report zero volume.
            bars[start].update(open=previous['open'],
                high=format(max(float(previous['high']), prices['high']), '.4f'),
                low=format(min(float(previous['low']), prices['low']), '.4f'),
                volume=max(previous['volume'] or 0, values['volume'][i] or 0))
    if not bars:
        raise ValueError('Provider returned no valid regular-session intraday prices')
    return list(bars.values())


class MarketFeed:
    def __init__(self, config, repo, saved=None):
        self.config, self.repo = copy.deepcopy(config), Path(repo)
        self.mode = config.get('mode', 'live')
        self.provider = config.get('provider', 'alphavantage_demo')
        if self.mode not in {'live', 'replay'} or self.provider not in {'alphavantage_demo', 'alphavantage', 'alpaca', 'tradier', 'yahoo_chart'}:
            raise ValueError('Unsupported finance feed mode or provider')
        symbols = config.get('symbols', ['IBM'])
        if not isinstance(symbols, list) or not 1 <= len(symbols) <= 100 or any(
                not isinstance(s, str) or not s or len(s) > 20 for s in symbols):
            raise ValueError('Configure 1..100 ticker symbols')
        if self.provider == 'alphavantage_demo' and symbols != ['IBM']:
            raise ValueError('The public demo supports IBM only; configure a provider key for other symbols')
        for field, default, minimum in [('refresh_seconds', 3600, 60), ('max_price_age_seconds', 345600, 0)]:
            value = config.get(field, default)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < minimum:
                raise ValueError(field + ' must be a finite number >= ' + str(minimum))
        if config.get('history_range', '1y') not in {'6mo', '1y', '2y', '5y'}:
            raise ValueError('Unsupported daily history range')
        self.lock = threading.RLock()
        self.request_refresh = threading.Event()
        self.state = copy.deepcopy(saved) if saved else {'bars': [], 'events': [], 'last_attempt_at': None,
            'last_success_at': None, 'errors': [], 'requests': 0, 'status': 'waiting_for_data'}
        if self.mode == 'live' and saved is None and config.get('bootstrap_file'):
            path = self.repo / config['bootstrap_file']
            self.state.update(json.loads(path.read_text()), status='cached')
        if self.mode == 'replay' and saved is None:
            path = self.repo / config['replay_file']
            self.state.update(json.loads(path.read_text()), status='replay',
                              replay_source_sha256=content_hash(json.loads(path.read_text())))

    def snapshot(self):
        with self.lock:
            return copy.deepcopy(self.state)

    def public_status(self, now, runtime=False):
        with self.lock:
            state = {key: copy.deepcopy(self.state.get(key)) for key in
                     ('status', 'last_attempt_at', 'last_success_at', 'errors', 'requests')}
        if self.mode == 'replay' and not runtime:
            state['status'] = 'ready'
        return {key: state.get(key) for key in ('status', 'last_attempt_at', 'last_success_at', 'errors', 'requests')} | {
            **({'mode': self.mode} if runtime else {}), 'provider': self.provider, 'now': iso(now),
            'configured_symbols': self.config.get('symbols', ['IBM']),
            'data_scope': 'daily reference prices' if self.provider.startswith('alphavantage') or self.provider == 'yahoo_chart' else 'provider market feed'}

    def _request(self, url, headers=None):
        request = Request(url, headers={'User-Agent': 'PersonalAgentFinance/0.1',
                                       'Accept': 'application/json', **(headers or {})})
        with urlopen(request, timeout=8) as response:
            body = response.read(4 * 1024 * 1024 + 1)
            if len(body) > 4 * 1024 * 1024:
                raise ValueError('Provider response exceeds the configured read limit')
        return body

    def _credential(self, name):
        path = self.config.get(name)
        if not path:
            raise ValueError('Provider credential file is not configured')
        value = (self.repo / path).read_text().strip()
        if not value:
            raise ValueError('Provider credential file is empty')
        return value

    def collect(self):
        """Network I/O runs outside the session lock; publication is separate."""
        now, results = time.time(), []
        symbols = self.config.get('symbols', ['IBM'])
        try:
            if self.provider == 'yahoo_chart':
                # Keep partial successes: one unavailable ticker must not erase the rest.
                for symbol in symbols:
                    url = 'https://query1.finance.yahoo.com/v8/finance/chart/' + urlquote(symbol, safe='') + '?' + urlencode({
                        'range': self.config.get('history_range', '1y'), 'interval': '1d', 'events': 'div,splits'})
                    try:
                        raw = json.loads(self._request(url, {'User-Agent': 'Mozilla/5.0'}))
                        received = time.time()
                        results.append({'source': 'yahoo_chart', 'symbol': symbol, 'kind': 'bars',
                            'collected_at': iso(received),
                            'data': yahoo_daily_bars(raw, symbol, received), 'raw_response': raw,
                            'requests': 1, 'url': url})
                    except Exception as exc:
                        results.append({'source': 'yahoo_chart', 'symbol': symbol, 'kind': 'error',
                            'error': type(exc).__name__ + ': daily history unavailable for ' + symbol,
                            'requests': 1, 'url': url})
                    intraday_url = 'https://query1.finance.yahoo.com/v8/finance/chart/' + urlquote(symbol, safe='') + '?' + urlencode({
                        'range': '5d', 'interval': '15m', 'includePrePost': 'false'})
                    try:
                        raw = json.loads(self._request(intraday_url, {'User-Agent': 'Mozilla/5.0'}))
                        received = time.time()
                        results.append({'source': 'yahoo_chart', 'symbol': symbol, 'kind': 'bars',
                            'interval': '15m', 'collected_at': iso(received),
                            'data': yahoo_intraday_bars(raw, symbol, received), 'raw_response': raw,
                            'requests': 1, 'url': intraday_url})
                    except Exception as exc:
                        results.append({'source': 'yahoo_chart', 'symbol': symbol, 'kind': 'error',
                            'error': type(exc).__name__ + ': 15-minute history unavailable for ' + symbol,
                            'requests': 1, 'url': intraday_url})
            elif self.provider.startswith('alphavantage'):
                key = 'demo' if self.provider == 'alphavantage_demo' else self._credential('api_key_file')
                bars, responses = [], []
                for symbol in symbols:
                    url = 'https://www.alphavantage.co/query?' + urlencode({
                        'function': 'TIME_SERIES_DAILY', 'symbol': symbol, 'apikey': key})
                    raw = self._request(url)
                    payload = json.loads(raw)
                    bars.extend(daily_bars(payload, self.provider, now))
                    responses.append(payload)
                results.append({'source': self.provider, 'kind': 'bars', 'data': bars,
                                'raw_response': responses,
                                'requests': len(symbols), 'url': 'https://www.alphavantage.co/query'})
            elif self.provider == 'tradier':
                host = 'sandbox.tradier.com' if self.config.get('sandbox', False) else 'api.tradier.com'
                url = 'https://' + host + '/v1/markets/quotes?' + urlencode({'symbols': ','.join(symbols)})
                raw = json.loads(self._request(url, {'Authorization': 'Bearer ' + self._credential('api_key_file')}))
                quotes = raw.get('quotes', {}).get('quote', [])
                if isinstance(quotes, dict):
                    quotes = [quotes]
                bars = []
                for row in quotes:
                    if row.get('last') is None or not row.get('trade_date'):
                        continue
                    stamp = float(row['trade_date']) / 1000
                    bars.append({'symbol': row['symbol'], 'price': str(row['last']), 'as_of': iso(stamp),
                        'available_at': iso(now), 'received_at': iso(now), 'currency': 'USD',
                        'provider': 'tradier', 'feed': 'sandbox_delayed' if host.startswith('sandbox') else 'consolidated',
                        'price_kind': 'last_trade', 'delay_seconds': 900 if host.startswith('sandbox') else 0})
                results.append({'source': 'tradier', 'kind': 'bars', 'data': bars, 'requests': 1,
                                'raw_response': raw,
                                'url': 'https://' + host + '/v1/markets/quotes'})
            else:
                url = 'https://data.alpaca.markets/v2/stocks/trades/latest?' + urlencode({
                    'symbols': ','.join(symbols), 'feed': self.config.get('feed', 'iex')})
                raw = json.loads(self._request(url, {'APCA-API-KEY-ID': self._credential('api_key_file'),
                    'APCA-API-SECRET-KEY': self._credential('api_secret_file')}))
                bars = [{'symbol': symbol, 'price': str(row['p']), 'as_of': row['t'],
                    'available_at': iso(now), 'received_at': iso(now), 'currency': 'USD', 'provider': 'alpaca',
                    'feed': self.config.get('feed', 'iex'), 'price_kind': 'last_trade', 'delay_seconds': 0}
                    for symbol, row in raw.get('trades', {}).items()]
                results.append({'source': 'alpaca', 'kind': 'bars', 'data': bars, 'requests': 1,
                                'raw_response': raw,
                                'url': 'https://data.alpaca.markets/v2/stocks/trades/latest'})
            if self.provider != 'yahoo_chart' and not results[-1]['data']:
                raise ValueError('Provider returned no prices')
        except Exception as exc:
            # Exceptions may contain authenticated URLs; never put those in a trace.
            results = [{'source': self.provider, 'kind': 'error', 'error': type(exc).__name__ + ': market data unavailable; check server-side configuration and entitlement', 'requests': 1}]
        if self.config.get('fed_events', True):
            try:
                url = 'https://www.federalreserve.gov/feeds/press_monetary.xml'
                body = self._request(url, {'Accept': 'application/rss+xml, text/xml'})
                results.append({'source': 'Federal Reserve', 'kind': 'events', 'data': fed_events(body, now),
                                'raw_response': body.decode('utf-8'),
                                'requests': 1, 'url': url})
            except Exception as exc:
                results.append({'source': 'Federal Reserve', 'kind': 'error',
                    'error': type(exc).__name__ + ': policy feed unavailable', 'requests': 1})
        return {'started_at': now, 'received_at': time.time(), 'results': results}

    def publish(self, batch):
        with self.lock:
            self.state['last_attempt_at'] = iso(batch['received_at'])
            self.state['errors'] = []
            for row in batch['results']:
                self.state['requests'] += row['requests']
                if row['kind'] == 'error':
                    self.state['errors'].append({'source': row['source'], 'error': row['error'],
                                                **({'symbol': row['symbol']} if row.get('symbol') else {})})
                elif row['kind'] == 'events':
                    items = {r['event_id']: r for r in self.state['events']}
                    items.update({r['event_id']: r for r in row['data']})
                    self.state['events'] = sorted(items.values(), key=lambda r: r['published_at'])[-500:]
                else:
                    intraday = row.get('interval') == '15m'
                    store = 'intraday_bars' if intraday else 'bars'
                    identity = 'bar_start_at' if intraday else 'as_of'
                    items = {(r['symbol'], r[identity]): r for r in self.state.get(store, [])}
                    items.update({(r['symbol'], r[identity]): r for r in row['data']})
                    self.state[store] = sorted(items.values(), key=lambda r: r[identity])[-10000:]
                    self.state['last_success_at'] = iso(batch['received_at'])
            self.state['status'] = 'degraded' if self.state['errors'] else 'ready'

    def history(self, symbol, now, limit=100, interval='1d'):
        if interval not in {'1d', '15m'}:
            raise ValueError('History interval must be 1d or 15m')
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
            raise ValueError('History limit must be 1..1000')
        with self.lock:
            visible = [row for row in self.state.get('intraday_bars' if interval == '15m' else 'bars', []) if row['symbol'] == symbol
                       and epoch(row['available_at']) <= now and epoch(row['as_of']) <= now]
            # Filter before selecting revisions so replay cannot see a later refresh.
            visible.sort(key=lambda row: (epoch(row['as_of']), epoch(row['available_at'])))
            daily, rows = {}, []
            for row in visible:
                if row.get('feed') == 'daily':
                    day = row.get('bar_date') or datetime.fromtimestamp(
                        epoch(row['as_of']), ZoneInfo('America/New_York')).date().isoformat()
                    daily[day] = row
                else:
                    rows.append(row)
            rows.extend(daily.values())
            rows.sort(key=lambda row: epoch(row['as_of']))
            rows = copy.deepcopy(rows[-limit:])
        if self.mode == 'replay':
            for row in rows:
                row['received_at'] = iso(now)
        return rows

    def quotes(self, symbols, now):
        result = []
        for symbol in symbols:
            rows = self.history(symbol, now, 2)
            if rows:
                row = copy.deepcopy(rows[-1])
                row['quote_id'] = content_hash({key: row[key] for key in ('symbol', 'price', 'as_of', 'provider', 'feed')})
                row['age_seconds'] = max(0, now - epoch(row['as_of']))
                row['previous_close'] = rows[-2]['price'] if len(rows) > 1 else None
                result.append(row)
        return {'quotes': result, 'missing_symbols': [s for s in symbols if s not in {r['symbol'] for r in result}],
                'observed_at': iso(now), 'feed_status': self.public_status(now)}

    def price(self, symbol, now):
        rows = self.quotes([symbol], now)['quotes']
        if not rows:
            raise ValueError('No time-available observed price; refresh or advance replay time')
        row = rows[0]
        if row['age_seconds'] > self.config.get('max_price_age_seconds', 4 * 86400):
            raise ValueError('Reference price is stale for a simulated order')
        return row

    def events(self, now, limit=30):
        if not 1 <= limit <= 100:
            raise ValueError('Event limit must be 1..100')
        with self.lock:
            rows = copy.deepcopy([row for row in self.state['events'] if epoch(row['available_at']) <= now
                and epoch(row['published_at']) <= now][-limit:])
        if self.mode == 'replay':
            for row in rows:
                row['received_at'] = iso(now)
        return rows
