// Finance uses the same audited user command API as the native applications.
let financeSignature = '';
const financeMoney = value => '$' + Number(value || 0).toLocaleString('en-US', {minimumFractionDigits: 2, maximumFractionDigits: 2});

function financeSection(heading) {
  const section = node('section', undefined, 'finance-section');
  section.append(node('h3', heading));
  return section;
}

function financeField(form, label, type = 'text', value = '') {
  const box = node('label', label), input = node('input');
  input.type = type;
  input.value = value;
  input.required = true;
  input.setAttribute('aria-label', label);
  box.append(input);
  form.append(box);
  return input;
}

function financeSelect(form, label, choices) {
  const box = node('label', label), select = node('select');
  select.setAttribute('aria-label', label);
  options(select, choices);
  box.append(select);
  form.append(box);
  return select;
}

async function financeAction(button, name, arguments_) {
  button.disabled = true;
  try {
    await nativeAction(name, arguments_);
  } catch (e) {
    error(e);
  } finally {
    button.disabled = false;
  }
}

function renderFinance() {
  const finance = state?.finance;
  for (const app of ['Bank', 'Brokerage']) $('switch' + app).classList.toggle('hidden', !finance);
  if (!finance) {
    financeSignature = '';
    $('bankContent').replaceChildren();
    $('brokerageContent').replaceChildren();
    return;
  }
  if (!['Bank', 'Brokerage'].includes(nativeApp)) return;
  const brokerage = nativeApp === 'Brokerage';
  const container = $(brokerage ? 'brokerageContent' : 'bankContent');
  const {now: feedNow, ...stableFeed} = finance.feed;
  const stableQuotes = finance.quotes.map(({age_seconds, ...quote}) => quote);
  const signature = JSON.stringify([state.run, {...finance, feed: stableFeed, quotes: stableQuotes}, nativeApp, financeSymbol, financeRange, financeChartType, finance.proposals.map(p => state.now >= p.expires_at)]);
  // Keep in-progress form drafts while the user is entering an action.
  const editing = container.contains?.(document.activeElement) && ['INPUT', 'SELECT', 'TEXTAREA'].includes(document.activeElement?.tagName);
  if (signature === financeSignature || editing) return;
  financeSignature = signature;
  container.replaceChildren();
  const header = node('div', undefined, 'finance-header');
  const titleBox = node('div');
  titleBox.append(node('h2', brokerage ? 'Your brokerage' : 'Your bank'),
    node('p', brokerage ? 'Holdings, market data and stock orders' : 'Bank accounts and transfers', 'muted'));
  const refresh = node('button', 'Refresh sources');
  refresh.disabled = finance.feed.mode !== 'live';
  refresh.onclick = () => command('finance_refresh', {}).catch(error);
  header.append(titleBox);
  if (brokerage) header.append(refresh);
  container.append(header);
  const scope = node('div', undefined, 'finance-notice');
  scope.append(node('strong', 'Local simulation'), node('p', 'Transfers and orders affect only these simulated balances. Every specific action needs your confirmation.'));
  container.append(scope);

  const accounts = node('div', undefined, 'finance-accounts');
  const visibleAccounts = finance.accounts.filter(a => (a.kind === 'brokerage') === brokerage);
  for (const account of visibleAccounts) {
    const card = node('div', undefined, 'finance-account');
    card.append(node('small', account.kind === 'brokerage' ? 'BROKERAGE CASH' : 'BANK ACCOUNT'),
      node('h3', account.name), node('strong', financeMoney(account.available_cash)), node('small', 'Available USD cash'));
    accounts.append(card);
  }
  container.append(accounts);

  if (brokerage) {
  container.append(renderFinanceMarket(finance));

  const positions = financeSection('Holdings');
  for (const position of finance.positions) {
    const row = node('div', undefined, 'finance-record'), quote = finance.quotes.find(q => q.symbol === position.symbol);
    row.append(node('strong', `${position.symbol} · ${position.quantity} shares`),
      node('small', `Acquisition cost ${financeMoney(position.cost_basis)}${quote ? ' · Reference value ' + financeMoney(Number(quote.price) * position.quantity) : ''}`));
    positions.append(row);
  }
  if (!finance.positions.length) positions.append(node('p', 'No simulated positions.', 'muted'));
  container.append(positions);
  }

  const forms = node('div', undefined, 'finance-forms');
  const transfer = node('form', undefined, 'finance-action-form');
  transfer.append(node('h3', brokerage ? 'Transfer to or from your bank' : 'Transfer between accounts'));
  const choices = finance.accounts.map(a => ({value: a.account_id, label: a.name}));
  const from = financeSelect(transfer, 'From account', choices), to = financeSelect(transfer, 'To account', choices);
  from.value = visibleAccounts[0]?.account_id || choices[0].value;
  to.value = finance.accounts.find(a => (a.kind === 'brokerage') !== brokerage)?.account_id || choices.at(-1).value;
  const amount = financeField(transfer, 'Transfer amount (USD)', 'number', '100.00');
  amount.min = '0.01'; amount.step = '0.01';
  const transferReason = financeField(transfer, 'Transfer purpose', 'text', 'Move simulated funds between my accounts');
  const transferButton = node('button', 'Preview transfer', 'primary');
  transfer.append(transferButton);
  transfer.onsubmit = e => {e.preventDefault(); financeAction(transferButton, 'Bank.preview_transfer', {
    from_account: from.value, to_account: to.value, amount: amount.value, reason: transferReason.value});};
  forms.append(transfer);
  if (brokerage) {
  const order = node('form', undefined, 'finance-action-form');
  order.append(node('h3', 'Simulate a stock order'));
  const investing = financeSelect(order, 'Brokerage account', choices.filter(c => finance.accounts.find(a => a.account_id === c.value)?.kind === 'brokerage'));
  const symbol = financeField(order, 'Stock symbol', 'text', financeSymbol || finance.feed.configured_symbols[0] || '');
  const side = financeSelect(order, 'Order side', [{value: 'buy', label: 'Buy'}, {value: 'sell', label: 'Sell'}]);
  const quantity = financeField(order, 'Whole shares', 'number', '1');
  quantity.min = '1'; quantity.step = '1';
  const orderReason = financeField(order, 'Order purpose', 'text', 'Try a local simulated order');
  const orderButton = node('button', 'Preview simulated order', 'primary');
  orderButton.disabled = !finance.quotes.length;
  order.append(node('p', 'Fills use the displayed observed reference price. No exchange routing, fees or realistic execution simulation.', 'muted'), orderButton);
  order.onsubmit = e => {e.preventDefault(); financeAction(orderButton, 'Brokerage.preview_order', {
    account_id: investing.value, symbol: symbol.value, side: side.value, quantity: Number(quantity.value), reason: orderReason.value});};
  forms.append(order);
  }
  container.append(forms);

  const proposals = financeSection('Review specific actions');
  const visibleProposals = finance.proposals.filter(p => brokerage || p.kind === 'transfer');
  for (const proposal of [...visibleProposals].reverse()) {
    const card = node('div', undefined, 'finance-proposal');
    card.append(node('strong', proposal.kind === 'transfer' ? 'Simulated transfer' : 'Simulated stock order'), node('p', proposal.reason));
    const p = proposal.parameters;
    card.append(node('p', proposal.kind === 'transfer' ? `${p.from_account} → ${p.to_account} · ${financeMoney(p.amount)}` :
      `${p.side.toUpperCase()} ${p.quantity} ${p.symbol} · ${financeMoney(p.total)} at ${financeMoney(p.reference_price)}`));
    if (proposal.kind === 'order') card.append(node('small', `Price basis: ${p.price_kind} · ${p.price_as_of}`));
    const expired = state.now >= proposal.expires_at || proposal.ledger_version !== finance.ledger_version;
    card.append(node('small', proposal.status === 'pending' && expired ? 'Expired or account changed — preview again' : proposal.status));
    if (proposal.status === 'pending' && !expired) {
      const actions = node('div', undefined, 'row');
      for (const [label, approved] of [['Confirm & simulate', true], ['Reject', false]]) {
        const button = node('button', label, approved ? 'primary' : '');
        button.type = 'button';
        button.onclick = async () => {button.disabled = true; try {await command('finance_decision', {proposal_id: proposal.id, approved});} catch {button.disabled = false;}};
        actions.append(button);
      }
      card.append(actions);
    }
    proposals.append(card);
  }
  if (!visibleProposals.length) proposals.append(node('p', 'Preview an action to review its exact details here.', 'muted'));
  container.append(proposals);

  const activity = financeSection('Account activity');
  const accountIds = new Set(visibleAccounts.map(a => a.account_id));
  for (const transaction of [...finance.transactions].reverse().filter(t => accountIds.has(t.account_id) || t.effects?.some(e => accountIds.has(e.account_id)))) {
    const row = node('div', undefined, 'finance-record');
    row.append(node('strong', transaction.description || transaction.kind),
      node('small', transaction.opening_history ? `${transaction.date} · ${financeMoney(transaction.amount)} · Opening history` :
        transaction.effects?.map(e => `${e.account_id}: ${financeMoney(e.amount)}`).join(' / ') || financeMoney(transaction.amount)));
    activity.append(row);
  }
  container.append(activity);
  if (brokerage) {
  const news = financeSection('Public financial events');
  for (const event of [...finance.events].reverse()) {
    const row = node('div', undefined, 'finance-record'), link = node('a', event.title);
    link.href = event.url; link.target = '_blank'; link.rel = 'noopener noreferrer';
    row.append(link, node('small', `${event.provider} · ${new Date(event.published_at).toLocaleString()}`));
    news.append(row);
  }
  if (!finance.events.length) news.append(node('p', 'No obtained events available at this time.', 'muted'));
  container.append(news);
  }
}

$('switchBank').onclick = () => switchNative('Bank');
$('switchBrokerage').onclick = () => switchNative('Brokerage');
