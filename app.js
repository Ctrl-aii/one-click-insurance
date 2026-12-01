const cities = [
  { name: 'Екатеринбург', code: 'SVX' },
  { name: 'Москва', code: 'MOW' },
  { name: 'Санкт-Петербург', code: 'LED' },
  { name: 'Казань', code: 'KZN' },
  { name: 'Сочи', code: 'AER' },
  { name: 'Новосибирск', code: 'OVB' },
  { name: 'Уфа', code: 'UFA' },
  { name: 'Тюмень', code: 'TJM' },
  { name: 'Пермь', code: 'PEE' },
  { name: 'Самара', code: 'KUF' }
];

const demoForecasts = {
  low: {
    risk_label: 'Низкий риск задержки',
    signal: 'Учебный сигнал: заметных факторов задержки нет',
    recommendation: 'По учебному прогнозу риск задержки низкий. Можно продолжить оформление поездки и посмотреть условия учебного полиса.'
  },
  medium: {
    risk_label: 'Есть риск задержки',
    signal: 'Учебный сигнал: возможны ограничения в аэропорту вылета',
    recommendation: 'Учебный прогноз отмечает возможные ограничения в аэропорту. Перед решением посмотрите условия полиса и уточните, какие события он покрывает.'
  },
  high: {
    risk_label: 'Высокий риск задержки',
    signal: 'Учебный сигнал: неблагоприятные условия могут повлиять на рейс',
    recommendation: 'Учебный прогноз показывает высокий риск задержки. Проверьте условия полиса до покупки билета: выплата зависит от правил и подтверждённых расходов.'
  }
};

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
const passengerCount = document.querySelector('#passenger-count');
const passengerMinus = document.querySelector('#passenger-minus');
const passengerPlus = document.querySelector('#passenger-plus');
const stepLabel = document.querySelector('#step-label');
const tripStep = document.querySelector('#trip-step');
const claimStep = document.querySelector('#claim-step');
const claimDescription = document.querySelector('#claim-description');
const claimSubmit = document.querySelector('#claim-submit');
const claimMessage = document.querySelector('#claim-message');
const assistantEyebrow = document.querySelector('#assistant-eyebrow');
const claimModal = document.querySelector('#claim-modal');
const cancelClaimButton = document.querySelector('#cancel-claim');
const closeClaimModalButton = document.querySelector('#close-claim-modal');

const selectedCities = { origin: cities[0], destination: cities[1] };
const localPolicies = new Map();
let passengers = 1;
let currentForecast = null;
let claimUnlocked = false;
let policySkipped = false;

function setStep(step) {
  if (step === 2 && !currentForecast) return;
  if (step === 3 && !claimUnlocked) return;

  stepLabel.textContent = `Шаг ${step} из 3`;
  tripStep.hidden = step === 3;
  claimStep.hidden = step !== 3;
  policyActions.hidden = step !== 2;

  for (const button of document.querySelectorAll('.next-step')) {
    const buttonStep = Number(button.dataset.step);
    button.disabled = buttonStep > 1 && (buttonStep === 2 ? !currentForecast : !claimUnlocked);
    button.classList.toggle('is-current', buttonStep === step);
    button.setAttribute('aria-current', buttonStep === step ? 'step' : 'false');
  }

  if (step === 1) {
    assistantEyebrow.textContent = 'Страховой помощник';
    if (!currentForecast) {
      assistantTitle.textContent = 'Подсказка появится здесь';
      assistantCopy.textContent = 'Проверь учебный прогноз, чтобы увидеть уровень риска и сигнал, на котором основана рекомендация.';
    }
  }

  if (step === 2 && currentForecast) {
    assistantEyebrow.textContent = 'Шаг 2 · предложение полиса';
    assistantTitle.textContent = currentForecast.risk_label;
  }

  if (step === 3) {
    assistantEyebrow.textContent = 'Шаг 3 · обращение по событию';
    assistantTitle.textContent = policySkipped ? 'Для обращения нужен полис' : 'Опишите событие по поездке';
    assistantCopy.textContent = policySkipped
      ? 'Предложение было пропущено. Вернитесь к шагу 2 и оформите полис, чтобы подать обращение.'
      : 'Форма готова. Проверка события и расчёт выплаты подключаются отдельной частью проекта.';
    claimSubmit.disabled = policySkipped;
    claimDescription.disabled = policySkipped;
    claimMessage.textContent = policySkipped
      ? 'Сначала оформите полис на шаге 2.'
      : 'После подключения обработки здесь появится решение с пунктом полиса.';
  }
}

for (const button of document.querySelectorAll('.next-step')) {
  button.addEventListener('click', () => setStep(Number(button.dataset.step)));
}

function showMessage(message, informational = false) {
  formMessage.textContent = message;
  formMessage.classList.toggle('is-info', informational);
}

function resetForecast() {
  currentForecast = null;
  claimUnlocked = false;
  policySkipped = false;
  policyActions.hidden = true;
  policyResult.textContent = '';
  assistantFooter.replaceChildren();
  const dot = document.createElement('span');
  dot.className = 'status-dot';
  assistantFooter.append(dot, document.createTextNode(' Ждём данные поездки'));
  showMessage('');
  setStep(1);
}

function closeCityPickers() {
  for (const kind of ['origin', 'destination']) {
    document.querySelector(`#${kind}-popover`).hidden = true;
    document.querySelector(`#${kind}-button`).setAttribute('aria-expanded', 'false');
  }
}

function renderCityOptions(kind, search = '') {
  const container = document.querySelector(`#${kind}-options`);
  const matches = cities.filter(city => city.name.toLowerCase().includes(search.trim().toLowerCase()));
  container.replaceChildren();

  if (!matches.length) {
    const empty = document.createElement('span');
    empty.className = 'city-empty';
    empty.textContent = 'Город не найден';
    container.append(empty);
    return;
  }

  for (const city of matches) {
    const option = document.createElement('button');
    option.type = 'button';
    option.className = 'city-option';
    option.classList.toggle('is-selected', city.code === selectedCities[kind].code);
    option.innerHTML = `<span>${city.name}</span><small>${city.code}</small>`;
    option.addEventListener('click', () => {
      selectedCities[kind] = city;
      document.querySelector(`#${kind}-value`).textContent = city.name;
      closeCityPickers();
      resetForecast();
    });
    container.append(option);
  }
}

for (const kind of ['origin', 'destination']) {
  const button = document.querySelector(`#${kind}-button`);
  const popover = document.querySelector(`#${kind}-popover`);
  const search = document.querySelector(`#${kind}-search`);

  button.addEventListener('click', () => {
    const opening = popover.hidden;
    closeCityPickers();
    if (opening) {
      popover.hidden = false;
      button.setAttribute('aria-expanded', 'true');
      search.value = '';
      renderCityOptions(kind);
      search.focus();
    }
  });

  search.addEventListener('input', () => renderCityOptions(kind, search.value));
}

document.addEventListener('click', event => {
  if (!event.target.closest('.city-picker')) closeCityPickers();
});

document.addEventListener('keydown', event => {
  if (event.key === 'Escape') closeCityPickers();
});

function updatePassengers() {
  passengerCount.textContent = `${passengers} ${passengers === 1 ? 'пассажир' : passengers < 5 ? 'пассажира' : 'пассажиров'}`;
  passengerMinus.disabled = passengers === 1;
  passengerPlus.disabled = passengers === 8;
  resetForecast();
}

passengerMinus.addEventListener('click', () => {
  if (passengers > 1) passengers -= 1;
  updatePassengers();
});

passengerPlus.addEventListener('click', () => {
  if (passengers < 8) passengers += 1;
  updatePassengers();
});

dateInput.addEventListener('change', resetForecast);
scenarioInput.addEventListener('change', resetForecast);
updatePassengers();

function browserForecast(details) {
  return {
    ...details,
    ...demoForecasts[details.scenario],
    forecast_place: `Город вылета: ${details.origin}`,
    forecasted_at: new Date().toISOString(),
    browser_demo: true
  };
}

async function loadForecast(details) {
  if (location.protocol === 'file:') return browserForecast(details);

  try {
    const response = await fetch(`/api/forecast?${new URLSearchParams(details)}`);
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || 'Не удалось получить прогноз.');
    return result;
  } catch (error) {
    if (error instanceof SyntaxError || error instanceof TypeError) return browserForecast(details);
    throw error;
  }
}

forecastButton.addEventListener('click', async () => {
  showMessage('');
  policyResult.textContent = '';
  policyActions.hidden = true;

  if (!dateInput.value) {
    showMessage('Выберите дату поездки.');
    return;
  }

  if (selectedCities.origin.code === selectedCities.destination.code) {
    showMessage('Выберите разные города отправления и прибытия.');
    return;
  }

  const details = {
    flight_id: `DEMO-${selectedCities.origin.code}-${selectedCities.destination.code}-${dateInput.value}-${passengers}`,
    departure_date: dateInput.value,
    origin: selectedCities.origin.name,
    destination: selectedCities.destination.name,
    scenario: scenarioInput.value
  };

  forecastButton.disabled = true;
  forecastButton.textContent = 'Проверяем…';

  try {
    const result = await loadForecast(details);
    currentForecast = result;
    assistantTitle.textContent = result.risk_label;
    assistantCopy.textContent = result.recommendation;
    assistantFooter.replaceChildren();
    const dot = document.createElement('span');
    dot.className = 'status-dot';
    assistantFooter.append(
      dot,
      document.createTextNode(` ${result.signal} · ${result.forecast_place} · ${new Date(result.forecasted_at).toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' })}`)
    );
    policyActions.hidden = false;
    policyConsent.checked = false;
    buyPolicyButton.disabled = true;
    setStep(2);
    if (result.browser_demo) showMessage('Демо работает в браузере. Полис сохранится только здесь.', true);
  } catch (error) {
    showMessage(error.message || 'Не удалось проверить прогноз.');
  } finally {
    forecastButton.disabled = false;
    forecastButton.textContent = 'Проверить прогноз';
  }
});

policyConsent.addEventListener('change', () => {
  buyPolicyButton.disabled = !policyConsent.checked;
});

function browserPolicy(forecast) {
  const key = `demo-policy:${forecast.flight_id}:${forecast.departure_date}:demo-v1`;
  let saved = localPolicies.get(key);

  if (!saved) {
    try {
      saved = JSON.parse(localStorage.getItem(key));
    } catch {
      saved = null;
    }
  }

  if (!saved) {
    saved = {
      policy_id: globalThis.crypto?.randomUUID?.() || `demo-${Date.now()}`,
      policy_version: 'demo-v1',
      browser_demo: true
    };
    try {
      localStorage.setItem(key, JSON.stringify(saved));
    } catch {
      saved.session_only = true;
    }
  }

  localPolicies.set(key, saved);
  return saved;
}

async function issuePolicy(forecast) {
  if (forecast.browser_demo) return browserPolicy(forecast);

  try {
    const response = await fetch('/api/policies', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        flight_id: forecast.flight_id,
        departure_date: forecast.departure_date,
        policy_version: 'demo-v1',
        consent: true
      })
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || 'Не удалось оформить полис.');
    return result;
  } catch (error) {
    if (error instanceof SyntaxError || error instanceof TypeError) return browserPolicy(forecast);
    throw error;
  }
}

buyPolicyButton.addEventListener('click', async () => {
  if (!currentForecast || !policyConsent.checked) return;

  buyPolicyButton.disabled = true;
  policyResult.textContent = 'Оформляем учебный полис…';

  try {
    const result = await issuePolicy(currentForecast);
    const storage = result.browser_demo ? result.session_only ? 'в этой вкладке' : 'в этом браузере' : 'в реестре демополисов';
    policyResult.textContent = `Учебный полис № ${result.policy_id} сохранён ${storage}. Версия условий: ${result.policy_version}.`;
    policySkipped = false;
    claimUnlocked = true;
    setStep(3);
  } catch (error) {
    policyResult.textContent = error.message || 'Не удалось оформить полис.';
    buyPolicyButton.disabled = false;
  }
});

skipPolicyButton.addEventListener('click', () => {
  policyActions.hidden = true;
  policyResult.textContent = 'Предложение пропущено. Полис не оформлен.';
  policySkipped = true;
  claimUnlocked = true;
  setStep(3);
});

claimSubmit.addEventListener('click', () => {
  if (policySkipped) return;
  if (!claimDescription.value.trim()) {
    claimMessage.textContent = 'Опишите событие, чтобы отправить обращение.';
    return;
  }
  claimModal.hidden = false;
  closeClaimModalButton.focus();
});

cancelClaimButton.addEventListener('click', () => {
  claimModal.hidden = true;
  claimMessage.textContent = 'Обращение отменено. Проверьте описание и отправьте его снова.';
  claimSubmit.focus();
});

closeClaimModalButton.addEventListener('click', () => {
  claimModal.hidden = true;
  claimMessage.textContent = 'Форма отправлена. Обработка появится после подключения части выплат.';
  claimSubmit.disabled = true;
  claimDescription.disabled = true;
});
