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
    signal: 'Учебный погодный сигнал: существенных факторов для аэропорта Кольцово не выявлено',
    recommendation: 'По учебному прогнозу погодных причин для задержки не видно. Это не гарантия вылета по расписанию. Если хотите, перед оформлением билета можно посмотреть условия демополиса.'
  },
  medium: {
    risk_label: 'Есть риск задержки',
    signal: 'Учебный погодный сигнал: порывы ветра в районе аэропорта Кольцово могут вызвать ограничения',
    recommendation: 'Порывистый ветер может повлиять на работу аэропорта и расписание рейса. Это предупреждение, а не подтверждение задержки. До покупки билета проверьте, какие задержки и расходы покрывает демополис.'
  },
  high: {
    risk_label: 'Высокий риск задержки',
    signal: 'Учебный погодный сигнал: сильный боковой ветер и низкая видимость могут ограничить работу аэропорта Кольцово',
    recommendation: 'Сочетание сильного бокового ветра и низкой видимости может привести к ограничениям и задержке рейса. Точный исход неизвестен. Сравните это событие с условиями демополиса до покупки.'
  },
  unavailable: {
    risk_label: 'Нет данных о погоде',
    signal: 'Учебный источник не вернул погодные данные для аэропорта Кольцово',
    recommendation: 'Сейчас нельзя оценить погодный риск. Отсутствие данных не означает, что риск низкий. Попробуйте проверить прогноз позже; условия демополиса можно посмотреть отдельно.'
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
const policySuccess = document.querySelector('#policy-success');
const policySuccessIcon = document.querySelector('#policy-success-icon');
const policySuccessEyebrow = document.querySelector('#policy-success-eyebrow');
const policySuccessTitle = document.querySelector('#policy-success-title');
const policySuccessCopy = document.querySelector('#policy-success-copy');
const passengerCount = document.querySelector('#passenger-count');
const passengerMinus = document.querySelector('#passenger-minus');
const passengerPlus = document.querySelector('#passenger-plus');
const tripStep = document.querySelector('#trip-step');
const assistantEyebrow = document.querySelector('#assistant-eyebrow');
const flightResult = document.querySelector('#flight-result');
const resultRoute = document.querySelector('#result-route');
const resultDate = document.querySelector('#result-date');
const resultFlightCode = document.querySelector('#result-flight-code');
const continueInsurance = document.querySelector('#continue-insurance');
const categoryMessage = document.querySelector('#category-message');
const insuranceModal = document.querySelector('#insurance-modal');
const insuranceModalClose = document.querySelector('#insurance-modal-close');
const policyOfferRoute = document.querySelector('#policy-offer-route');
const policyOfferRisk = document.querySelector('#policy-offer-risk');
const policyOfferSignal = document.querySelector('#policy-offer-signal');

const selectedCities = { origin: cities[0], destination: cities[4] };
const localPolicies = new Map();
let passengers = 1;
let currentForecast = null;
let policyDecision = null;

function openInsuranceModal() {
  if (!currentForecast) return;
  insuranceModal.hidden = false;
  document.body.classList.add('has-open-modal');
  insuranceModalClose.focus();
}

function closeInsuranceModal() {
  if (insuranceModal.hidden) return;
  insuranceModal.hidden = true;
  document.body.classList.remove('has-open-modal');
  continueInsurance.focus();
}

function setStep(step) {
  if (step === 2 && !currentForecast) return;

  tripStep.hidden = false;
  policyActions.hidden = step !== 2 || policyDecision !== null;
  policySuccess.hidden = step !== 2 || policyDecision === null;

  if (step === 1) {
    closeInsuranceModal();
    assistantEyebrow.textContent = 'Страховой помощник';
    if (!currentForecast) {
      assistantTitle.textContent = 'Защитите поездку от неожиданностей';
      assistantCopy.textContent = 'После поиска билетов покажем учебный прогноз для выбранного города вылета и объясним, когда может помочь полис.';
    }
  }

  if (step === 2 && currentForecast) {
    assistantEyebrow.textContent = 'Предложение полиса';
    assistantTitle.textContent = currentForecast.risk_label;
    openInsuranceModal();
  }

}

function showMessage(message, informational = false) {
  formMessage.textContent = message;
  formMessage.classList.toggle('is-info', informational);
}

function resetForecast() {
  currentForecast = null;
  policyDecision = null;
  flightResult.hidden = true;
  policyActions.hidden = true;
  policySuccess.hidden = true;
  policyResult.textContent = '';
  policyResult.hidden = true;
  policyConsent.checked = false;
  buyPolicyButton.disabled = true;
  continueInsurance.textContent = 'Продолжить';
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

document.querySelector('#swap-route').addEventListener('click', () => {
  [selectedCities.origin, selectedCities.destination] = [selectedCities.destination, selectedCities.origin];
  document.querySelector('#origin-value').textContent = selectedCities.origin.name;
  document.querySelector('#destination-value').textContent = selectedCities.destination.name;
  resetForecast();
});

for (const tab of document.querySelectorAll('.travel-tab')) {
  tab.addEventListener('click', () => {
    const category = tab.dataset.category;
    if (category !== 'Авиа') {
      categoryMessage.textContent = `Раздел «${category}» показан для примера. В учебном прототипе работает поиск авиабилетов.`;
      return;
    }
    categoryMessage.textContent = '';
    for (const item of document.querySelectorAll('.travel-tab')) {
      const selected = item === tab;
      item.classList.toggle('is-selected', selected);
      item.setAttribute('aria-pressed', String(selected));
    }
  });
}

document.addEventListener('click', event => {
  if (!event.target.closest('.city-picker')) closeCityPickers();
});

document.addEventListener('keydown', event => {
  if (event.key === 'Escape') {
    closeCityPickers();
    closeInsuranceModal();
  }
});

insuranceModal.addEventListener('click', event => {
  if (event.target === insuranceModal) closeInsuranceModal();
});

insuranceModalClose.addEventListener('click', closeInsuranceModal);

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
const tomorrow = new Date();
tomorrow.setDate(tomorrow.getDate() + 1);
const localDate = new Date(tomorrow.getTime() - tomorrow.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
dateInput.min = localDate;
dateInput.value = '2026-12-05';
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
    flight_id: `DEMO-${selectedCities.origin.code}-${selectedCities.destination.code}`,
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
    assistantTitle.textContent = 'Прогноз готов';
    assistantCopy.textContent = result.recommendation;
    assistantFooter.replaceChildren();
    const dot = document.createElement('span');
    dot.className = 'status-dot';
    assistantFooter.append(
      dot,
      document.createTextNode(` ${result.signal} · ${result.forecast_place} · ${new Date(result.forecasted_at).toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' })}`)
    );
    resultRoute.textContent = `${result.origin} — ${result.destination}`;
    resultDate.textContent = new Date(`${result.departure_date}T12:00:00`).toLocaleDateString('ru-RU', { day: 'numeric', month: 'long', year: 'numeric' });
    resultFlightCode.textContent = `Демо · ${selectedCities.origin.code} — ${selectedCities.destination.code}`;
    flightResult.hidden = false;
    policyActions.hidden = true;
    policyDecision = null;
    policySuccess.hidden = true;
    policyResult.hidden = true;
    policyResult.textContent = '';
    policyConsent.checked = false;
    buyPolicyButton.disabled = true;
    continueInsurance.textContent = 'Продолжить';
    policyOfferRoute.textContent = `${result.origin} — ${result.destination}`;
    policyOfferRisk.textContent = result.risk_label;
    policyOfferSignal.textContent = result.signal;
    setStep(1);
    flightResult.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    if (result.browser_demo) showMessage('Демо работает в браузере. Полис сохранится только здесь.', true);
  } catch (error) {
    showMessage(error.message || 'Не удалось проверить прогноз.');
  } finally {
    forecastButton.disabled = false;
    forecastButton.innerHTML = '<span aria-hidden="true">⌕</span> Найти билеты';
  }
});

continueInsurance.addEventListener('click', () => {
  if (policyDecision === 'skipped') {
    policyDecision = null;
    policySuccess.hidden = true;
    policyActions.hidden = false;
    policyConsent.checked = false;
    buyPolicyButton.disabled = true;
    continueInsurance.textContent = 'Продолжить';
  }
  setStep(2);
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

function savePolicyRecord(policy) {
  const save = storage => {
    const stored = JSON.parse(storage.getItem('demo-issued-policies') || '[]');
    const records = Array.isArray(stored) ? stored : [];
    const existingIndex = records.findIndex(item => item.policy_id === policy.policy_id);
    if (existingIndex === -1) records.push(policy);
    else records[existingIndex] = { ...records[existingIndex], ...policy };
    storage.setItem('demo-issued-policies', JSON.stringify(records));
  };

  try {
    save(localStorage);
    return true;
  } catch {
    try {
      save(sessionStorage);
      return true;
    } catch {
      return false;
    }
  }
}

buyPolicyButton.addEventListener('click', async () => {
  if (!currentForecast || !policyConsent.checked) return;

  buyPolicyButton.disabled = true;
  policyResult.textContent = 'Оформляем учебный полис…';
  policyResult.hidden = false;

  try {
    const result = await issuePolicy(currentForecast);
    const storage = result.browser_demo ? result.session_only ? 'в этой вкладке' : 'в этом браузере' : 'в реестре демополисов';
    policyDecision = 'issued';
    policySuccessIcon.textContent = '✓';
    policySuccessEyebrow.textContent = 'ПОЛИС СОХРАНЁН';
    policySuccessTitle.textContent = 'Учебный полис оформлен';
    policySuccessCopy.textContent = `Полис № ${result.policy_id} сохранён ${storage}. Версия условий: ${result.policy_version}.`;
    policyActions.hidden = true;
    policySuccess.hidden = false;
    policyResult.hidden = true;
    continueInsurance.textContent = 'Посмотреть полис';
    const policy = {
      ...result,
      flight_id: currentForecast.flight_id,
      departure_date: currentForecast.departure_date,
      origin: currentForecast.origin,
      destination: currentForecast.destination,
      passenger_count: passengers,
      risk_label: currentForecast.risk_label,
      forecast_signal: currentForecast.signal,
      forecast_scenario: currentForecast.scenario,
      issued_at: result.created_at || new Date().toISOString()
    };
    if (!savePolicyRecord(policy)) policySuccessCopy.textContent += ' Информация останется доступна только до закрытия этой вкладки.';
    policySuccessTitle.focus();
  } catch (error) {
    policyResult.textContent = error.message || 'Не удалось оформить полис.';
    policyResult.hidden = false;
    buyPolicyButton.disabled = false;
  }
});

skipPolicyButton.addEventListener('click', () => {
  policyDecision = 'skipped';
  policySuccessIcon.textContent = '–';
  policySuccessEyebrow.textContent = 'СТРАХОВКА НЕ ОФОРМЛЕНА';
  policySuccessTitle.textContent = 'Вы продолжаете без страховки';
  policySuccessCopy.textContent = 'Демополис не оформлен. Если передумаете, вернитесь к предложению в карточке рейса.';
  policyActions.hidden = true;
  policySuccess.hidden = false;
  policyResult.hidden = true;
  continueInsurance.textContent = 'Вернуться к предложению';
  policySuccessTitle.focus();
});
