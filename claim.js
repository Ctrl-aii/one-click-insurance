const claimDescription = document.querySelector('#claim-description');
const claimSubmit = document.querySelector('#claim-submit');
const claimMessage = document.querySelector('#claim-message');
const claimModal = document.querySelector('#claim-modal');
const cancelClaimButton = document.querySelector('#cancel-claim');
const confirmClaimButton = document.querySelector('#confirm-claim');

claimSubmit.addEventListener('click', () => {
  if (!claimDescription.value.trim()) {
    claimMessage.textContent = 'Опишите событие, чтобы отправить обращение.';
    claimDescription.focus();
    return;
  }
  claimMessage.textContent = '';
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
  claimMessage.textContent = 'Обращение отправлено. Обработка появится после подключения части выплат.';
  claimSubmit.disabled = true;
  claimDescription.disabled = true;
});
