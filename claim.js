const claimForm = document.querySelector('#claim-form');
const claimPolicy = document.querySelector('#claim-policy');
const claimMissing = document.querySelector('#claim-missing');
const claimDescription = document.querySelector('#claim-description');
const claimDate = document.querySelector('#claim-date');
const claimMessage = document.querySelector('#claim-message');
const claimSubmit = document.querySelector('#claim-submit');
const claimModal = document.querySelector('#claim-modal');
const cancelClaimButton = document.querySelector('#cancel-claim');
const confirmClaimButton = document.querySelector('#confirm-claim');

let policy = null;

try {
  let policies = JSON.parse(localStorage.getItem('demo-issued-policies') || '[]');
  if (!policies.length) policies = JSON.parse(sessionStorage.getItem('demo-issued-policies') || '[]');
  policy = policies[policies.length - 1] || null;
} catch {
  try {
    const policies = JSON.parse(sessionStorage.getItem('demo-issued-policies') || '[]');
    policy = policies[policies.length - 1] || null;
  } catch {
    policy = null;
  }
}

if (policy) {
  claimPolicy.textContent = `Полис № ${policy.policy_id} · ${policy.origin} — ${policy.destination} · ${policy.departure_date}`;
  claimPolicy.hidden = false;
} else {
  claimMissing.hidden = false;
  claimForm.hidden = true;
}

claimForm.addEventListener('submit', event => {
  event.preventDefault();
  if (!policy || !claimForm.reportValidity()) return;
  claimModal.hidden = false;
  cancelClaimButton.focus();
});

cancelClaimButton.addEventListener('click', () => {
  claimModal.hidden = true;
  claimMessage.textContent = 'Отправка отменена. Можно продолжить редактирование.';
  claimSubmit.focus();
});

const claimResult = document.querySelector('#claim-result');
const claimHours = document.querySelector('#claim-delay-hours');
const claimMinutes = document.querySelector('#claim-delay-minutes');
const claimCarrier = document.querySelector('#claim-carrier');

const DECISIONS = {
  APPROVE_CONDITIONAL: { title: 'Предварительно положена выплата', cls: '' },
  DENY: { title: 'Выплата по этим данным не положена', cls: 'is-deny' },
  NEED_INFO: { title: 'Нужно больше данных', cls: 'is-wait' },
  MANUAL_REVIEW: { title: 'Нужна проверка специалистом', cls: 'is-wait' }
};
const MISSING = { delay_minutes: 'время задержки', carrier_confirmation: 'подтверждение задержки от перевозчика', receipts_present: 'чеки', expenses_by_hour: 'расходы по часам' };
const CURRENCY = { RUB: '₽', EUR: '€', USD: '$' };

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function renderResult(claim, where) {
  const result = claim.result;
  const view = DECISIONS[result.decision] || DECISIONS.MANUAL_REVIEW;
  claimResult.replaceChildren();
  claimResult.className = `claim-result ${view.cls}`.trim();
  claimResult.append(element('h2', view.title));
  if (result.decision === 'APPROVE_CONDITIONAL' && result.amount != null) {
    claimResult.append(element('p', `${result.amount} ${CURRENCY[result.currency] || result.currency}`, 'claim-amount'));
  }
  if (result.missing.length) {
    claimResult.append(element('p', 'Чего не хватает:'));
    const missing = element('ul');
    result.missing.forEach(code => missing.append(element('li', MISSING[code] || code)));
    claimResult.append(missing);
  }
  claimResult.append(element('p', 'Как посчитали:'));
  const steps = element('ol');
  result.steps.forEach(step => steps.append(element('li', step)));
  claimResult.append(steps);
  claimResult.append(element('p', `Обращение № ${claim.claim_id}. Расчёт ${where}. ${result.limitation} Это предварительное решение на учебных условиях, а не обещание выплаты.`, 'claim-note'));
  claimResult.hidden = false;
  claimResult.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
}

async function calculateOnServer(payload) {
  const response = await fetch('/api/claims', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload)
  });
  if (response.status === 422) {
    const body = await response.json().catch(() => ({}));
    throw Object.assign(new Error(typeof body.detail === 'string' ? body.detail : 'Проверьте данные обращения.'), { userFacing: true });
  }
  if (!response.ok) throw new Error(`server ${response.status}`);
  return response.json();
}

async function calculateInBrowser(payload) {
  const response = await fetch('terms/demo_models.json');
  const models = (await response.json()).models;
  const inputs = ClaimsEngine.buildInputs(payload.delay_minutes, payload.carrier_confirmation);
  return {
    claim_id: `demo-${Date.now()}`,
    policy_id: payload.policy_id,
    policy_version: payload.policy_version,
    event_date: payload.event_date,
    description: payload.description,
    created_at: new Date().toISOString(),
    result: ClaimsEngine.evaluateClaim(payload.policy_version, inputs, models)
  };
}

const claimHistory = document.querySelector('#claim-history');

async function renderHistory() {
  if (!policy) return;
  const claims = await Api.claimsFor(policy.policy_id);
  claimHistory.replaceChildren();
  if (!claims.length) {
    claimHistory.hidden = true;
    return;
  }
  claimHistory.append(element('h2', 'Ваши обращения по этому полису'));
  const list = element('ul');
  claims.forEach(claim => {
    const view = DECISIONS[claim.result.decision] || DECISIONS.MANUAL_REVIEW;
    const amount = claim.result.decision === 'APPROVE_CONDITIONAL' && claim.result.amount != null
      ? ` · ${claim.result.amount} ${CURRENCY[claim.result.currency] || claim.result.currency}` : '';
    list.append(element('li', `${claim.event_date}: ${view.title}${amount}`));
  });
  claimHistory.append(list);
  claimHistory.hidden = false;
}

renderHistory();

confirmClaimButton.addEventListener('click', async () => {
  claimModal.hidden = true;
  claimSubmit.disabled = true;
  claimMessage.textContent = 'Считаем решение…';
  const payload = {
    policy_id: String(policy.policy_id),
    policy_version: policy.policy_version || 'demo-v1',
    event_date: claimDate.value,
    description: claimDescription.value.trim(),
    delay_minutes: Number(claimHours.value || 0) * 60 + Number(claimMinutes.value || 0),
    carrier_confirmation: claimCarrier.checked
  };

  let claim;
  let where = 'выполнен на сервере';
  try {
    claim = await calculateOnServer(payload);
  } catch (error) {
    if (error.userFacing) {
      claimMessage.textContent = error.message;
      claimSubmit.disabled = false;
      return;
    }
    try {
      claim = await calculateInBrowser(payload);
      where = 'выполнен в браузере, сервер недоступен';
    } catch {
      claimMessage.textContent = 'Не удалось посчитать решение. Попробуйте ещё раз.';
      claimSubmit.disabled = false;
      return;
    }
  }

  Api.rememberClaim(claim);
  renderResult(claim, where);
  renderHistory();
  claimMessage.textContent = 'Обращение сохранено в демо.';
  [claimDescription, claimDate, claimHours, claimMinutes, claimCarrier].forEach(field => { field.disabled = true; });
});
