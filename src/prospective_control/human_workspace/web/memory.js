// Concrete approvals and user-safe explanations share the existing session API.
let approvalSignature = '', explanationData = null;

function resetMemoryControls() {
  approvalSignature = ''; explanationData = null;
  $('explanationSheet').close();
  $('explanationContent').replaceChildren();
  $('explanationFeedback').value = '';
  $('actionApprovals').replaceChildren();
  $('actionApprovals').classList.add('hidden');
}

function actionParameters(value) {
  if (value === null || typeof value !== 'object') return node('span', value === null ? 'None' : String(value));
  if (Array.isArray(value)) {
    const list = node('ul');
    for (const item of value) {const row = node('li'); row.append(actionParameters(item)); list.append(row);}
    return list;
  }
  const list = node('dl', undefined, 'action-parameters');
  for (const [key, item] of Object.entries(value)) {
    list.append(node('dt', title(key)));
    const detail = node('dd'); detail.append(actionParameters(item)); list.append(detail);
  }
  return list;
}

function renderMemoryControls() {
  const records = (state?.approvals || []).filter(row => !['executed', 'rejected'].includes(row.status));
  const signature = JSON.stringify([state?.run, records, state?.world_version,
    records.map(row => state.now >= row.expires_at)]);
  if (signature === approvalSignature) return;
  approvalSignature = signature;
  const box = $('actionApprovals'); box.replaceChildren(); box.classList.toggle('hidden', !records.length);
  for (const proposal of records) {
    const card = node('section', undefined, 'action-approval');
    card.append(node('h3', 'Review this action'), node('strong', toolLabel(proposal.tool)), node('p', proposal.reason));
    card.append(actionParameters(proposal.arguments));
    const expired = proposal.valid_now !== true || state.now >= proposal.expires_at || state.world_version !== proposal.world_version;
    if (proposal.status === 'pending' && !expired) {
      card.append(node('small', 'This confirmation applies only to the details above.'));
      const actions = node('div', undefined, 'row');
      for (const [label, approved] of [['Confirm & execute', true], ['Reject', false]]) {
        const button = node('button', label, approved ? 'primary' : ''); button.type = 'button';
        button.onclick = async () => {button.disabled = true; try {await command('action_decision', {proposal_id: proposal.id, approved});} catch {button.disabled = false;}};
        actions.append(button);
      }
      card.append(actions);
    } else {
      card.append(node('p', proposal.status === 'uncertain' ? 'The result is uncertain. Reconciliation is required before another attempt.' : 'This action expired or your instructions or its context changed. A new proposal is required.', 'muted'));
      if (proposal.status === 'pending') {
        const dismiss = node('button', 'Dismiss'); dismiss.type = 'button';
        dismiss.onclick = async () => {dismiss.disabled = true; try {await command('action_decision', {proposal_id: proposal.id, approved: false});} catch {dismiss.disabled = false;}};
        card.append(dismiss);
      }
    }
    box.append(card);
  }
}

async function showExplanation(eventId) {
  const epoch = viewEpoch;
  try {
    const data = await api('explanation?event_id=' + encodeURIComponent(eventId));
    if (epoch !== viewEpoch) return;
    explanationData = data;
    const box = $('explanationContent'); box.replaceChildren();
    box.append(node('p', data.reason, 'explanation-reason'));
    for (const uncertainty of data.uncertainties) box.append(node('p', 'Still uncertain: ' + uncertainty, 'muted'));
    for (const source of data.evidence) {
      const card = node('section', undefined, 'explanation-source');
      card.append(node('strong', source.kind === 'user_statement' ? 'What you said' : source.kind === 'scheduled_trigger' ? 'What triggered this' : 'Information obtained' + (source.app ? ' · ' + appLabel(source.app) : '')),
        node('small', new Date(source.time * 1000).toLocaleString()), node('p', source.text));
      box.append(card);
    }
    if (!data.evidence.length) box.append(node('p', 'The recorded basis is shown above. No original user statement or application excerpt is included in this projection.', 'muted'));
    if (data.legacy_decision_summary) {
      const details = node('details'); details.append(node('summary', 'Earlier decision summary'), node('p', data.legacy_decision_summary)); box.append(details);
    }
    $('stopExplanation').classList.toggle('hidden', !data.task_keys.length && !data.matter_keys.length);
    $('explanationFeedback').value = '';
    $('explanationSheet').showModal();
  } catch (e) {error(e);}
}

async function explanationFeedback(prefix) {
  if (!explanationData) return;
  const correction = $('explanationFeedback').value.trim();
  try {
    await command('feedback', {event_id: explanationData.event_id, rating: 'unhelpful', share: true,
      text: `${prefix}${correction ? ': ' + correction : ''}. Regarding: ${explanationData.reason}`});
    $('explanationSheet').close();
  } catch (e) {error(e);}
}

$('closeExplanation').onclick = () => $('explanationSheet').close();
$('incorrectExplanation').onclick = () => explanationFeedback('This understanding is incorrect');
$('outdatedExplanation').onclick = () => explanationFeedback('This information is outdated; please recheck before continuing');
$('stopExplanation').onclick = async () => {
  try {
    for (const key of explanationData.matter_keys.length ? [] : explanationData.task_keys) {
      const task = state.tasks.find(row => row.key === key);
      if (task?.status === 'active') await command('task', {key, expected_version: task.version, status: 'paused'});
    }
    for (const key of explanationData.matter_keys) {
      const matter = state.matters.find(row => row.key === key);
      if (matter && !['resolved', 'dismissed'].includes(matter.status)) await command('matter', {key, expected_version: matter.version, status: 'dismissed'});
    }
    $('explanationSheet').close();
  } catch (e) {error(e);}
};
