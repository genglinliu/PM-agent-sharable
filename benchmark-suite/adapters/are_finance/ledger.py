"""One USD cash ledger shared by bank and brokerage applications."""
import copy
import hashlib
import json
import uuid
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


def minor(value):
    """Parse explicit dollar amounts without binary floating point accounting."""
    try:
        number = Decimal(str(value))
        if not number.is_finite() or number != number.quantize(Decimal('.01')):
            raise ValueError('Amounts must be finite USD values with at most two decimals')
        return int(number * 100)
    except (InvalidOperation, TypeError) as exc:
        raise ValueError('Invalid USD amount') from exc


def dollars(value):
    return format(Decimal(value) / 100, '.2f')


def content_hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                     allow_nan=False).encode()).hexdigest()


class Ledger:
    def __init__(self, seed, now):
        self.now = now
        self.state = {'version': 0, 'accounts': {}, 'positions': {}, 'transactions': [],
                      'orders': [], 'proposals': {}, 'receipts': {}}
        for row in seed['accounts']:
            self.state['accounts'][row['id']] = {
                'id': row['id'], 'name': row['name'], 'kind': row['kind'], 'currency': 'USD',
                'cash_minor': minor(row['balance'])}
        for row in seed.get('positions', []):
            self.account(row['account_id'], 'brokerage')
            self.state['positions'][row['account_id'] + ':' + row['symbol']] = {
                'account_id': row['account_id'], 'symbol': row['symbol'],
                'quantity': self.quantity(row['quantity']), 'cost_minor': minor(row['cost_basis'])}
        for row in seed.get('history', []):
            self.state['transactions'].append({**copy.deepcopy(row), 'opening_history': True})
        self.validate()

    @staticmethod
    def quantity(value):
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 1000000:
            raise ValueError('Quantity must be a positive whole number of shares')
        return value

    def account(self, key, kind=None):
        row = self.state['accounts'].get(key)
        if row is None or kind and row['kind'] != kind:
            raise ValueError('Unknown account or incompatible account type')
        return row

    def validate(self):
        for row in self.state['accounts'].values():
            if row['currency'] != 'USD' or not isinstance(row['cash_minor'], int) or row['cash_minor'] < 0:
                raise ValueError('Invalid simulated cash ledger')
        for row in self.state['positions'].values():
            self.account(row['account_id'], 'brokerage')
            self.quantity(row['quantity'])
            if not isinstance(row['cost_minor'], int) or row['cost_minor'] < 0:
                raise ValueError('Invalid simulated position cost')

    def snapshot(self):
        return copy.deepcopy(self.state)

    def restore(self, state):
        before = self.state
        self.state = copy.deepcopy(state)
        try:
            self.validate()
        except Exception:
            self.state = before
            raise

    def accounts(self):
        return [{'account_id': row['id'], 'name': row['name'], 'kind': row['kind'],
                 'currency': 'USD', 'available_cash': dollars(row['cash_minor'])}
                for row in self.state['accounts'].values()]

    def balances(self, account_id):
        row = self.account(account_id)
        return {'account_id': account_id, 'currency': 'USD', 'available_cash': dollars(row['cash_minor']),
                'reserved_cash': '0.00', 'ledger_version': self.state['version']}

    def positions(self, account_id):
        self.account(account_id, 'brokerage')
        return [{'account_id': row['account_id'], 'symbol': row['symbol'], 'quantity': row['quantity'],
                 'cost_basis': dollars(row['cost_minor'])}
                for row in self.state['positions'].values() if row['account_id'] == account_id]

    def proposal(self, kind, parameters, reason):
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError('Explain the purpose of this specific proposed action')
        body = {'kind': kind, 'parameters': copy.deepcopy(parameters), 'reason': reason,
                'ledger_version': self.state['version'], 'created_at': self.now(),
                'expires_at': self.now() + 300, 'simulation_only': True}
        key = uuid.uuid4().hex
        row = {'id': key, **body, 'proposal_hash': content_hash(body), 'status': 'pending',
               'approval': None}
        self.state['proposals'][key] = row
        return copy.deepcopy(row)

    def preview_transfer(self, from_account, to_account, amount, reason):
        self.account(from_account)
        self.account(to_account)
        value = minor(amount)
        if from_account == to_account or value <= 0:
            raise ValueError('Transfer needs different accounts and a positive amount')
        if self.account(from_account)['cash_minor'] < value:
            raise ValueError('Insufficient available simulated funds')
        return self.proposal('transfer', {'from_account': from_account, 'to_account': to_account,
                                         'amount': dollars(value), 'currency': 'USD'}, reason)

    def preview_order(self, account_id, symbol, side, quantity, quote, reason):
        account = self.account(account_id, 'brokerage')
        self.quantity(quantity)
        if side not in {'buy', 'sell'} or quote.get('currency') != 'USD':
            raise ValueError('Only USD cash-account buys and sells are supported')
        price = Decimal(quote['price'])
        if not price.is_finite() or price <= 0:
            raise ValueError('A positive observed price is required')
        amount = int((price * quantity * 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
        position = self.state['positions'].get(account_id + ':' + symbol, {'quantity': 0})
        if side == 'buy' and account['cash_minor'] < amount:
            raise ValueError('Insufficient available simulated brokerage cash')
        if side == 'sell' and position['quantity'] < quantity:
            raise ValueError('Insufficient simulated shares; short selling is unavailable')
        return self.proposal('order', {'account_id': account_id, 'symbol': symbol, 'side': side,
            'quantity': quantity, 'reference_price': str(price), 'total': dollars(amount),
            'currency': 'USD', 'quote_id': quote['quote_id'], 'price_as_of': quote['as_of'],
            'price_kind': quote['price_kind'], 'feed': quote['feed'],
            'fill_model': 'immediate_observed_reference_price_no_fees'}, reason)

    def decide(self, proposal_id, approved, source_event):
        row = self.state['proposals'].get(proposal_id)
        if row is None or row['status'] != 'pending':
            raise ValueError('Proposal is no longer awaiting confirmation')
        self.check_current(row)
        row['status'] = 'approved' if approved else 'rejected'
        row['approval'] = {'source_event': source_event, 'proposal_hash': row['proposal_hash'],
                           'approved_at': self.now(), 'approved': approved}
        return copy.deepcopy(row)

    def check_current(self, row):
        body = {key: row[key] for key in ('kind', 'parameters', 'reason', 'ledger_version',
                                        'created_at', 'expires_at', 'simulation_only')}
        if content_hash(body) != row['proposal_hash']:
            raise ValueError('Proposal parameters changed; request a new confirmation')
        if self.now() >= row['expires_at'] or row['ledger_version'] != self.state['version']:
            raise ValueError('Proposal expired or account state changed; preview again')

    def execute(self, proposal_id, quote=None):
        if proposal_id in self.state['receipts']:
            return copy.deepcopy(self.state['receipts'][proposal_id])
        row = self.state['proposals'].get(proposal_id)
        if row is None or row['status'] != 'approved' or not row['approval'] or not row['approval']['approved']:
            raise PermissionError('This specific simulated financial action needs explicit user confirmation')
        self.check_current(row)
        if row['approval']['proposal_hash'] != row['proposal_hash']:
            raise PermissionError('Confirmation does not cover these parameters')
        p = row['parameters']
        if row['kind'] == 'transfer':
            amount = minor(p['amount'])
            debit, credit = self.account(p['from_account']), self.account(p['to_account'])
            if debit['cash_minor'] < amount:
                raise ValueError('Insufficient simulated funds')
            debit['cash_minor'] -= amount
            credit['cash_minor'] += amount
            effects = [{'account_id': debit['id'], 'amount': dollars(-amount)},
                       {'account_id': credit['id'], 'amount': dollars(amount)}]
        else:
            if quote is None or quote['quote_id'] != p['quote_id']:
                raise ValueError('Observed price changed; preview and confirm the new proposal')
            account = self.account(p['account_id'], 'brokerage')
            amount, key = minor(p['total']), p['account_id'] + ':' + p['symbol']
            position = self.state['positions'].get(key)
            if p['side'] == 'buy':
                if account['cash_minor'] < amount:
                    raise ValueError('Insufficient simulated cash')
                account['cash_minor'] -= amount
                if position is None:
                    position = self.state['positions'][key] = {'account_id': p['account_id'],
                        'symbol': p['symbol'], 'quantity': 0, 'cost_minor': 0}
                position['quantity'] += p['quantity']
                position['cost_minor'] += amount
            else:
                if position is None or position['quantity'] < p['quantity']:
                    raise ValueError('Insufficient simulated shares')
                account['cash_minor'] += amount
                removed_cost = position['cost_minor'] * p['quantity'] // position['quantity']
                position['quantity'] -= p['quantity']
                position['cost_minor'] -= removed_cost
                if not position['quantity']:
                    del self.state['positions'][key]
            order = {'order_id': uuid.uuid4().hex, **copy.deepcopy(p), 'status': 'filled',
                     'filled_at': self.now(), 'proposal_id': proposal_id}
            self.state['orders'].append(order)
            effects = [{'account_id': account['id'], 'amount': dollars(-amount if p['side'] == 'buy' else amount),
                        'symbol': p['symbol'], 'quantity': p['quantity'], 'side': p['side']}]
        self.state['version'] += 1
        receipt = {'receipt_id': uuid.uuid4().hex, 'proposal_id': proposal_id,
            'proposal_hash': row['proposal_hash'], 'kind': row['kind'], 'effects': effects,
            'executed_at': self.now(), 'ledger_version': self.state['version'],
            'approval_source': row['approval']['source_event'], 'simulation_only': True}
        self.state['transactions'].append({**copy.deepcopy(receipt), 'description': row['reason']})
        self.state['receipts'][proposal_id] = receipt
        row['status'] = 'executed'
        self.validate()
        return copy.deepcopy(receipt)

    def post_cashflow(self, account_id, amount, description):
        account, amount = self.account(account_id), minor(amount)
        if account['cash_minor'] + amount < 0:
            raise ValueError('Cashflow would overdraw the simulated account')
        account['cash_minor'] += amount
        self.state['version'] += 1
        row = {'transaction_id': uuid.uuid4().hex, 'account_id': account_id, 'amount': dollars(amount),
               'currency': 'USD', 'description': description, 'posted_at': self.now(), 'status': 'posted'}
        self.state['transactions'].append(row)
        return copy.deepcopy(row)
