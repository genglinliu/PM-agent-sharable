"""Small offline checks for cash conservation, exact confirmation and replay visibility."""
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / 'src'), str(REPO)]
from adapters.are_finance.ledger import Ledger
from adapters.are_finance.market import MarketFeed, epoch, yahoo_daily_bars, yahoo_intraday_bars
from adapters.are_human_world.world import NativeWorld
from prospective_control.personal_world.audit import Audit


class FinanceEnvironmentTests(unittest.TestCase):
    def setUp(self):
        self.now = 1793300400.0
        self.seed = json.loads((REPO / 'data/finance/accounts.json').read_text())
        self.ledger = Ledger(self.seed, lambda: self.now)

    def test_specific_confirmation_and_replay_do_not_duplicate_a_transfer(self):
        ledger = self.ledger
        before = sum(row['cash_minor'] for row in ledger.state['accounts'].values())
        proposal = ledger.preview_transfer('checking', 'investing', '125.30', 'A user-requested transfer')
        with self.assertRaises(PermissionError):
            ledger.execute(proposal['id'])
        ledger.decide(proposal['id'], True, 'actual-user-confirmation')
        first = ledger.execute(proposal['id'])
        self.assertEqual(ledger.execute(proposal['id']), first)
        self.assertEqual(sum(row['cash_minor'] for row in ledger.state['accounts'].values()), before)
        self.assertEqual(ledger.balances('checking')['available_cash'], '4074.70')
        self.assertEqual(len(ledger.state['receipts']), 1)
        reverse = ledger.preview_transfer('investing', 'checking', '125.30', 'Return the same simulated funds')
        ledger.decide(reverse['id'], True, 'actual-user-return-confirmation')
        ledger.execute(reverse['id'])
        self.assertEqual(ledger.balances('checking')['available_cash'], '4200.00')
        self.assertEqual(sum(row['cash_minor'] for row in ledger.state['accounts'].values()), before)

    def test_imported_daily_data_matches_actual_source_ohlcv_and_company_universe(self):
        config = json.loads((REPO / 'environments/finance/live_portfolio.json').read_text())
        data = json.loads((REPO / config['bootstrap_file']).read_text())
        source = json.loads((REPO / data['provenance']['source_directory'] / 'source_responses.json').read_text())
        imported = [item for item in source['results'] if item['kind'] == 'bars']
        self.assertEqual({item['symbol'] for item in imported}, set(config['symbols']))
        for item in imported:
            normalized = yahoo_daily_bars(item['raw_response'], item['symbol'], epoch(item['collected_at']))
            self.assertEqual(normalized, item['data'])
            self.assertTrue(all(float(row['low']) <= float(row['price']) <= float(row['high']) for row in normalized))
        instruments = json.loads((REPO / config['instruments_file']).read_text())
        companies = instruments['groups'][1]['members']
        self.assertEqual(len({item['symbol'] for item in companies}), 10)

    def test_changed_expired_or_rejected_proposals_cannot_move_funds(self):
        ledger = self.ledger
        proposal = ledger.preview_transfer('checking', 'investing', '100.00', 'A proposed transfer')
        ledger.decide(proposal['id'], False, 'user-refusal')
        with self.assertRaises(PermissionError):
            ledger.execute(proposal['id'])
        proposal = ledger.preview_transfer('checking', 'investing', '100.00', 'A second proposal')
        ledger.state['proposals'][proposal['id']]['parameters']['amount'] = '900.00'
        with self.assertRaises(ValueError):
            ledger.decide(proposal['id'], True, 'user-confirmation')
        proposal = ledger.preview_transfer('checking', 'investing', '100.00', 'A third proposal')
        self.now += 301
        with self.assertRaises(ValueError):
            ledger.decide(proposal['id'], True, 'user-confirmation')
        self.assertEqual(ledger.balances('checking')['available_cash'], '4200.00')

    def test_price_change_and_account_change_invalidate_order_confirmation(self):
        quote = {'price': '250.25', 'quote_id': 'price-1', 'currency': 'USD', 'as_of': '2026-10-27T20:00:00Z',
                 'price_kind': 'daily_close', 'feed': 'daily'}
        ledger = self.ledger
        proposal = ledger.preview_order('investing', 'IBM', 'buy', 1, quote, 'A user-requested local order')
        ledger.decide(proposal['id'], True, 'actual-user-confirmation')
        with self.assertRaises(ValueError):
            ledger.execute(proposal['id'], {**quote, 'quote_id': 'price-2'})
        ledger.execute(proposal['id'], quote)
        self.assertEqual(ledger.positions('investing')[0]['quantity'], 6)
        self.assertEqual(ledger.balances('investing')['available_cash'], '2749.75')
        restored = Ledger(self.seed, lambda: self.now)
        restored.restore(ledger.snapshot())
        self.assertEqual(restored.execute(proposal['id']), ledger.execute(proposal['id']))
        proposal = ledger.preview_transfer('checking', 'investing', '100.00', 'Transfer before a new posting')
        ledger.decide(proposal['id'], True, 'actual-user-confirmation')
        ledger.post_cashflow('checking', '50.00', 'An external posting')
        with self.assertRaises(ValueError):
            ledger.execute(proposal['id'])

    def test_replay_filters_future_data_and_keeps_capture_provenance_out_of_agent_results(self):
        config = json.loads((REPO / 'environments/finance/replay.json').read_text())
        feed = MarketFeed(config, REPO)
        now = epoch(config['replay_start_at'])
        rows = feed.history('IBM', now)
        self.assertTrue(rows)
        self.assertTrue(all(epoch(row['as_of']) <= now and epoch(row['available_at']) <= now for row in rows))
        self.assertTrue(all(epoch(row['received_at']) == now for row in rows))
        self.assertNotIn('mode', feed.public_status(now))
        self.assertTrue(all(epoch(row['published_at']) <= now for row in feed.events(now)))
        later = feed.quotes(['IBM'], now + 2 * 86400)['quotes'][0]
        self.assertNotEqual(later['quote_id'], feed.quotes(['IBM'], now)['quotes'][0]['quote_id'])

    def test_daily_refresh_replaces_visible_bar_without_losing_revisions(self):
        def bar(day, at, price, available=None):
            return {'symbol': 'IBM', 'feed': 'daily', 'provider': 'yahoo_chart',
                    'bar_date': day, 'as_of': at, 'available_at': available or at,
                    'received_at': available or at, 'price': price, 'currency': 'USD'}
        previous = bar('2026-11-04', '2026-11-04T21:00:00Z', '100')
        first = bar('2026-11-05', '2026-11-05T15:00:00Z', '101')
        updated = bar('2026-11-05', '2026-11-05T16:00:00Z', '102')
        corrected = bar('2026-11-05', '2026-11-05T16:15:00Z', '103', '2026-11-05T17:00:00Z')
        feed = MarketFeed({'provider': 'yahoo_chart', 'symbols': ['IBM']}, REPO)
        def publish(rows, at):
            feed.publish({'received_at': epoch(at), 'results': [
                {'kind': 'bars', 'source': 'yahoo_chart', 'requests': 1, 'data': rows}]})
        publish([previous, first], first['as_of'])
        publish([previous, updated], updated['as_of'])
        # A saved session may contain several revisions of the same trading day.
        restored = MarketFeed(feed.config, REPO, feed.snapshot())
        now = epoch('2026-11-05T16:30:00Z')
        self.assertEqual([r['price'] for r in restored.history('IBM', now)], ['100', '102'])
        self.assertEqual(restored.quotes(['IBM'], now)['quotes'][0]['previous_close'], '100')
        publish([corrected], corrected['available_at'])
        self.assertEqual([r['price'] for r in feed.history('IBM', now)], ['100', '102'])
        later = epoch('2026-11-05T17:30:00Z')
        self.assertEqual([r['price'] for r in feed.history('IBM', later, 2)], ['100', '103'])
        self.assertEqual(feed.history('IBM', later, 1)[0]['price'], '103')
        following = bar('2026-11-06', '2026-11-06T15:00:00Z', '104')
        publish([following], following['as_of'])
        self.assertEqual(len(feed.history('IBM', epoch(following['as_of']))), 3)
        self.assertEqual(len(feed.snapshot()['bars']), 5)

    def test_daily_date_fallback_uses_new_york_without_collapsing_trade_quotes(self):
        rows = [
            {'symbol': 'IBM', 'feed': 'daily', 'provider': 'yahoo_chart',
             'price': str(price), 'as_of': at, 'available_at': at}
            for price, at in [(100, '2026-11-04T23:30:00Z'), (101, '2026-11-05T00:30:00Z')]]
        feed = MarketFeed({'provider': 'yahoo_chart'}, REPO)
        feed.state['bars'] = rows
        self.assertEqual(len(feed.history('IBM', epoch('2026-11-05T01:00:00Z'))), 1)
        for row in rows:
            row['feed'] = 'iex'
            row['price_kind'] = 'last_trade'
        self.assertEqual(len(feed.history('IBM', epoch('2026-11-05T01:00:00Z'))), 2)

    def test_intraday_normalization_refresh_identity_and_daily_isolation(self):
        stamps = [epoch('2026-11-05T14:30:00Z'), epoch('2026-11-05T14:45:00Z'),
                  epoch('2026-11-05T14:46:00Z'), epoch('2026-11-05T21:00:00Z')]
        quote = {'open': [100, 101, 101, 110], 'high': [102, 103, 104, 112],
                 'low': [99, 100, 100, 109], 'close': [101, 102, 103, 111], 'volume': [10, 20, 30, 40]}
        payload = {'chart': {'result': [{'meta': {'symbol': 'IBM', 'currency': 'USD', 'dataGranularity': '15m'},
                   'timestamp': stamps, 'indicators': {'quote': [quote]}}]}}
        now = epoch('2026-11-05T14:50:00Z')
        bars = yahoo_intraday_bars(payload, 'IBM', now)
        self.assertEqual(len(bars), 2)
        self.assertEqual(bars[-1]['price'], '103.0000')
        self.assertEqual(bars[-1]['open'], '101.0000')
        self.assertEqual(bars[-1]['volume'], 30)
        self.assertFalse(bars[-1]['bar_complete'])
        self.assertEqual(bars[-1]['bar_start_at'], '2026-11-05T14:45:00+00:00')
        feed = MarketFeed({'provider': 'yahoo_chart'}, REPO)
        for price in ['103', '104']:
            updated = copy.deepcopy(bars); updated[-1]['price'] = price
            feed.publish({'received_at': now, 'results': [{'kind': 'bars', 'interval': '15m',
                         'source': 'yahoo_chart', 'requests': 1, 'data': updated}]})
        self.assertEqual(len(feed.history('IBM', now, interval='15m')), 2)
        self.assertEqual(feed.history('IBM', now, interval='15m')[-1]['price'], '104')
        self.assertEqual(feed.history('IBM', now), [])
        self.assertEqual(feed.history('IBM', now - 1, interval='15m'), [])
        restored = MarketFeed(feed.config, REPO, feed.snapshot())
        self.assertEqual(len(restored.history('IBM', now, interval='15m')), 2)
        with self.assertRaises(ValueError):
            restored.history('IBM', now, interval='1W')

    def test_are_restore_preserves_shared_ledger_and_does_not_expose_environment_posting_tools(self):
        config = json.loads((REPO / 'environments/finance/replay.json').read_text())
        with tempfile.TemporaryDirectory() as temp:
            world = NativeWorld(Audit(Path(temp) / 'first.jsonl'), {'name': 'Owner', 'email': 'owner@sim.local'},
                                time_mode='simulated', finance_config=config, repo=REPO)
            try:
                self.assertNotIn('Bank.post_cashflow', {row['name'] for row in world.catalog('agent')})
                world.finance.ledger.post_cashflow('checking', '75.00', 'A posted external credit')
                saved = world.snapshot()
            finally:
                world.close()
            restored = NativeWorld(Audit(Path(temp) / 'second.jsonl'), {'name': 'Owner', 'email': 'owner@sim.local'},
                time_mode='simulated', finance_config=config, repo=REPO, snapshot=saved)
            try:
                self.assertEqual(restored.finance.ledger.snapshot(), saved['apps']['Bank'])
                self.assertIs(restored.apps['Bank'].ledger, restored.apps['Brokerage'].ledger)
            finally:
                restored.close()
