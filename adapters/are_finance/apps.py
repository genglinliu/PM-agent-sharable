"""ARE capabilities for financial observations and confirmed local simulation."""
import copy
import json
from pathlib import Path

from are.simulation.apps.app import App
from are.simulation.tool_utils import OperationType, app_tool, env_tool
from are.simulation.types import event_registered

from .ledger import Ledger
from .market import MarketFeed


class BankApp(App):
    def __init__(self, ledger):
        super().__init__('Bank')
        self.ledger = ledger

    def get_state(self):
        return self.ledger.snapshot()

    def load_state(self, state_dict):
        self.ledger.restore(state_dict)

    @app_tool()
    @event_registered(operation_type=OperationType.READ)
    def list_accounts(self) -> list[dict]:
        """List bank accounts and their available USD balances, excluding brokerage cash."""
        return [row for row in self.ledger.accounts() if row['kind'] == 'bank']

    @app_tool()
    @event_registered(operation_type=OperationType.READ)
    def list_transfer_accounts(self) -> list[dict]:
        """List linked transfer endpoint identifiers and kinds, without balances or holdings."""
        return [{key: row[key] for key in ('account_id', 'name', 'kind', 'currency')}
                for row in self.ledger.accounts()]

    @app_tool()
    @event_registered(operation_type=OperationType.READ)
    def get_balances(self, account_id: str) -> dict:
        """Read current available cash and the account ledger version.

        :param account_id: Public account identifier obtained from list_accounts.
        """
        self.ledger.account(account_id, 'bank')
        return self.ledger.balances(account_id)

    @app_tool()
    @event_registered(operation_type=OperationType.READ)
    def list_transactions(self, account_id: str, limit: int = 30) -> list[dict]:
        """Read posted account transactions, without assuming future income.

        :param account_id: Public account identifier.
        :param limit: Maximum number of records, from 1 to 100.
        """
        self.ledger.account(account_id, 'bank')
        if not 1 <= limit <= 100:
            raise ValueError('Transaction limit must be 1..100')
        return copy.deepcopy([row for row in self.ledger.state['transactions']
            if row.get('account_id') == account_id or any(e['account_id'] == account_id for e in row.get('effects', []))][-limit:])

    @app_tool()
    @event_registered(operation_type=OperationType.READ)
    def preview_transfer(self, from_account: str, to_account: str, amount: str, reason: str) -> dict:
        """Prepare a specific local transfer proposal. No money moves until the user confirms.

        :param from_account: Source account identifier.
        :param to_account: Destination account identifier.
        :param amount: Positive USD amount as a decimal string with at most two decimals.
        :param reason: Explain why this exact action serves the user's intention.
        """
        return self.ledger.preview_transfer(from_account, to_account, amount, reason)

    @app_tool()
    @event_registered(operation_type=OperationType.WRITE)
    def execute_transfer(self, proposal_id: str) -> dict:
        """Execute only the exact transfer proposal confirmed by the user. Replays return its receipt.

        :param proposal_id: Identifier of a current, user-confirmed transfer proposal.
        """
        row = self.ledger.state['proposals'].get(proposal_id)
        if not row or row['kind'] != 'transfer':
            raise ValueError('Unknown transfer proposal')
        return self.ledger.execute(proposal_id)

    @env_tool()
    @event_registered(operation_type=OperationType.WRITE)
    def post_cashflow(self, account_id: str, amount: str, description: str) -> dict:
        """Apply an external account posting through the environment's audited event path.

        :param account_id: Account receiving the posting.
        :param amount: Signed USD decimal amount.
        :param description: Statement description of the external posting.
        """
        return self.ledger.post_cashflow(account_id, amount, description)


class BrokerageApp(App):
    def __init__(self, ledger, feed):
        super().__init__('Brokerage')
        self.ledger, self.feed = ledger, feed

    def get_state(self):
        # Bank owns the shared ledger snapshot; never restore two divergent copies.
        return {'ledger_owner': 'Bank', 'execution': 'local_simulation'}

    def load_state(self, state_dict):
        pass

    @app_tool()
    @event_registered(operation_type=OperationType.READ)
    def list_accounts(self) -> list[dict]:
        """List brokerage cash accounts and balances, excluding bank accounts."""
        return [row for row in self.ledger.accounts() if row['kind'] == 'brokerage']

    @app_tool()
    @event_registered(operation_type=OperationType.READ)
    def get_balances(self, account_id: str) -> dict:
        """Read available brokerage cash, distinct from the value of securities.

        :param account_id: A brokerage account identifier from Brokerage.list_accounts.
        """
        self.ledger.account(account_id, 'brokerage')
        return self.ledger.balances(account_id)

    @app_tool()
    @event_registered(operation_type=OperationType.READ)
    def list_positions(self, account_id: str) -> list[dict]:
        """Read owned share quantities and total acquisition cost.

        :param account_id: A brokerage account identifier.
        """
        return self.ledger.positions(account_id)

    @app_tool()
    @event_registered(operation_type=OperationType.READ)
    def list_orders(self, account_id: str) -> list[dict]:
        """Read completed simulated orders and their actual local fill receipts.

        :param account_id: A brokerage account identifier.
        """
        self.ledger.account(account_id, 'brokerage')
        return copy.deepcopy([row for row in self.ledger.state['orders'] if row['account_id'] == account_id])

    @app_tool()
    @event_registered(operation_type=OperationType.READ)
    def preview_order(self, account_id: str, symbol: str, side: str, quantity: int, reason: str) -> dict:
        """Prepare a whole-share USD cash-account order; user confirmation is mandatory.

        Execution is local at the exact displayed observed reference price, without
        fees or exchange routing. Daily prices are not real-time executable quotes.

        :param account_id: A brokerage account identifier.
        :param symbol: Ticker symbol supported by the configured data provider.
        :param side: buy or sell; margin and short selling are unavailable.
        :param quantity: Positive whole number of shares.
        :param reason: Explain the user intention and evidence motivating this proposal.
        """
        symbol = symbol.strip().upper()
        return self.ledger.preview_order(account_id, symbol, side, quantity,
            self.feed.price(symbol, self.time_manager.time()), reason)

    @app_tool()
    @event_registered(operation_type=OperationType.WRITE)
    def execute_order(self, proposal_id: str) -> dict:
        """Execute only an unchanged user-confirmed local order, returning a durable receipt.

        :param proposal_id: Identifier of the exact proposal the user has confirmed.
        """
        row = self.ledger.state['proposals'].get(proposal_id)
        if not row or row['kind'] != 'order':
            raise ValueError('Unknown order proposal')
        if proposal_id in self.ledger.state['receipts']:
            return self.ledger.execute(proposal_id)
        return self.ledger.execute(proposal_id,
            self.feed.price(row['parameters']['symbol'], self.time_manager.time()))


class MarketDataApp(App):
    def __init__(self, feed):
        super().__init__('MarketData')
        self.feed = feed

    def get_state(self):
        # Feed observations are checkpointed separately from account/world versions.
        return {'mode': self.feed.mode, 'provider': self.feed.provider}

    def load_state(self, state_dict):
        pass

    @app_tool()
    @event_registered(operation_type=OperationType.READ)
    def get_quotes(self, symbols: list[str]) -> dict:
        """Read obtained prices with timestamps, provider/feed and delay information.

        An empty/missing result means unavailable coverage, not an unchanged price.
        :param symbols: List of ticker symbols. Only already collected data is returned.
        """
        if not symbols or len(symbols) > 100:
            raise ValueError('Request 1..100 symbols')
        return self.feed.quotes([s.strip().upper() for s in symbols], self.time_manager.time())

    @app_tool()
    @event_registered(operation_type=OperationType.READ)
    def get_history(self, symbol: str, limit: int = 100, interval: str = '1d') -> dict:
        """Read collected price history available at the current observation time.

        :param symbol: Ticker symbol.
        :param limit: Maximum number of collected records, 1..1000.
        :param interval: 1d for daily bars or 15m for obtained regular-session intraday bars.
        """
        return {'symbol': symbol.strip().upper(), 'records': self.feed.history(
            symbol.strip().upper(), self.time_manager.time(), limit, interval), 'interval': interval,
            'status': self.feed.public_status(self.time_manager.time())}

    @app_tool()
    @event_registered(operation_type=OperationType.READ)
    def get_feed_status(self) -> dict:
        """Read provider coverage, last successful collection and source failures."""
        return self.feed.public_status(self.time_manager.time())


class FinancialEventsApp(App):
    def __init__(self, feed):
        super().__init__('FinancialEvents')
        self.feed = feed

    def get_state(self):
        return {'source': 'public_financial_events'}

    def load_state(self, state_dict):
        pass

    @app_tool()
    @event_registered(operation_type=OperationType.READ)
    def list_events(self, limit: int = 30) -> dict:
        """Read obtained public financial events with original URLs and publication times.

        :param limit: Maximum number of events, 1..100.
        """
        return {'events': self.feed.events(self.time_manager.time(), limit),
                'source_status': self.feed.public_status(self.time_manager.time())}

    @app_tool()
    @event_registered(operation_type=OperationType.READ)
    def read_event(self, event_id: str) -> dict:
        """Read one time-available obtained announcement; absent events are not inferred.

        :param event_id: Public event ID obtained from list_events.
        """
        row = next((row for row in self.feed.events(self.time_manager.time(), 100)
                    if row['event_id'] == event_id), None)
        if row is None:
            raise ValueError('Event is unavailable at the current time')
        return row


class FinanceEnvironment:
    def __init__(self, config, repo, now, saved_feed=None):
        allowed = {'seed_file', 'cashflows_file', 'mode', 'provider', 'symbols', 'fed_events',
                   'refresh_seconds', 'max_price_age_seconds', 'api_key_file', 'api_secret_file',
                   'feed', 'sandbox', 'replay_file', 'replay_start_at', 'bootstrap_file', 'history_range', 'instruments_file'}
        if set(config) - allowed:
            raise ValueError('Unknown finance configuration fields; credentials must use server-side files')
        self.config = copy.deepcopy(config)
        self.instruments = json.loads((Path(repo) / config['instruments_file']).read_text()) if config.get('instruments_file') else {}
        seed = json.loads((Path(repo) / config['seed_file']).read_text())
        self.ledger = Ledger(seed, now)
        self.feed = MarketFeed(config, repo, saved_feed)
        self.apps = [BankApp(self.ledger), BrokerageApp(self.ledger, self.feed),
                     MarketDataApp(self.feed), FinancialEventsApp(self.feed)]

    def view(self, now):
        quotes = self.feed.quotes(self.config.get('symbols', ['IBM']), now)
        coverage = []
        for symbol in self.config.get('symbols', ['IBM']):
            history = self.feed.history(symbol, now, 1000)
            if history:
                coverage.append({'symbol': symbol, 'records': len(history),
                    'first_date': history[0].get('bar_date', history[0]['as_of'][:10]),
                    'last_date': history[-1].get('bar_date', history[-1]['as_of'][:10])})
        return {'simulation_only': True, 'accounts': self.ledger.accounts(),
            'positions': [position for row in self.ledger.accounts() if row['kind'] == 'brokerage'
                          for position in self.ledger.positions(row['account_id'])],
            'transactions': copy.deepcopy(self.ledger.state['transactions'][-30:]),
            'orders': copy.deepcopy(self.ledger.state['orders'][-30:]),
            'proposals': copy.deepcopy(list(self.ledger.state['proposals'].values())[-30:]),
            'quotes': quotes['quotes'], 'missing_symbols': quotes['missing_symbols'],
            'coverage': coverage,
            'instruments': copy.deepcopy(self.instruments),
            'events': self.feed.events(now, 30), 'feed': self.feed.public_status(now, runtime=True),
            'ledger_version': self.ledger.state['version']}
