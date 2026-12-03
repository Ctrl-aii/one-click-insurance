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

confirmClaimButton.addEventListener('click', () => {
  claimModal.hidden = true;
  claimMessage.textContent = 'Обращение сохранено в демо. Проверка события и расчёт выплаты подключаются отдельной задачей.';
  claimDescription.disabled = true;
  claimDate.disabled = true;
  document.querySelector('#claim-submit').disabled = true;
});
