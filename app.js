const dateInput = document.querySelector('#departure-date');
const scenarioInput = document.querySelector('#forecast-scenario');
const forecastButton = document.querySelector('#forecast-button');
const assistantTitle = document.querySelector('#assistant-title');
const assistantCopy = document.querySelector('#assistant-copy');
const assistantFooter = document.querySelector('#assistant-footer');
const policyActions = document.querySelector('#policy-actions');
const policyConsent = document.querySelector('#policy-consent');
const buyPolicyButton = document.querySelector('#buy-policy');
const skipPolicyButton = document.querySelector('#skip-policy');
const formMessage = document.querySelector('#form-message');
const policyResult = document.querySelector('#policy-result');

let currentForecast = null;

forecastButton.addEventListener('click', async () => {
  formMessage.textContent = '';
  policyResult.textContent = '';
  policyActions.hidden = true;

  if (!dateInput.value) {
    formMessage.textContent = 'Выберите дату поездки.';
    return;
  }

  forecastButton.disabled = true;
  forecastButton.textContent = 'Проверяем…';

  try {
    const query = new URLSearchParams({
      flight_id: 'DEMO-EKB-MOW-001',
      departure_date: dateInput.value,
      scenario: scenarioInput.value
    });
    const response = await fetch(`/api/forecast?${query}`);
    const result = await response.json();

    if (!response.ok) throw new Error(result.detail || 'Не удалось получить прогноз.');

    currentForecast = result;
    assistantTitle.textContent = result.risk_label;
    assistantCopy.textContent = result.recommendation;
    assistantFooter.replaceChildren();
    const statusDot = document.createElement('span');
    statusDot.className = 'status-dot';
    assistantFooter.append(
      statusDot,
      document.createTextNode(` ${result.signal} · ${result.forecast_place} · ${new Date(result.forecasted_at).toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' })}`)
    );
    policyActions.hidden = false;
    policyConsent.checked = false;
    buyPolicyButton.disabled = true;
  } catch (error) {
    formMessage.textContent = error.message;
  } finally {
    forecastButton.disabled = false;
    forecastButton.textContent = 'Проверить прогноз';
  }
});

policyConsent.addEventListener('change', () => {
  buyPolicyButton.disabled = !policyConsent.checked;
});

buyPolicyButton.addEventListener('click', async () => {
  if (!currentForecast || !policyConsent.checked) return;

  buyPolicyButton.disabled = true;
  policyResult.textContent = 'Оформляем учебный полис…';

  try {
    const response = await fetch('/api/policies', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        flight_id: currentForecast.flight_id,
        departure_date: currentForecast.departure_date,
        policy_version: 'demo-v1',
        consent: true
      })
    });
    const result = await response.json();

    if (!response.ok) throw new Error(result.detail || 'Не удалось оформить полис.');

    policyResult.textContent = `Учебный полис оформлен. Номер: ${result.policy_id}. Версия условий: ${result.policy_version}.`;
  } catch (error) {
    policyResult.textContent = error.message;
    buyPolicyButton.disabled = false;
  }
});

skipPolicyButton.addEventListener('click', () => {
  policyActions.hidden = true;
  policyResult.textContent = 'Предложение пропущено. Полис не оформлен.';
});
