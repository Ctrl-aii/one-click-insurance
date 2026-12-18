let mvpForecastState = null;
let mvpPolicy = null;
let mvpBookingId = null;
let mvpClaimRequestId = 0;
let mvpClaimPreview = null;
let mvpClaimPreviewRequest = null;
let mvpClaimSubmissionId = null;
let mvpSavedClaim = null;
let mvpAssistantConfigured = false;
let mvpAssistantStatus = 'checking';
window.mvpClaimAmount = 0;

function showMvpForecast() {
  if (![1, 3].includes(page) || !mvpForecastState) return;
  const weather = document.querySelector('.weatherCompact');
  const note = document.querySelector('.weatherNote');
  const source = document.querySelector('.compactWeather > small');
  if (!weather || !note) return;

  if (mvpForecastState.kind === 'loading') {
    if (weather.textContent !== 'Проверяем прогноз…') weather.textContent = 'Проверяем прогноз…';
    if (note.textContent !== 'Источник прогноза проверяется.') note.textContent = 'Источник прогноза проверяется.';
    if (source && source.textContent !== 'Прогноз погоды для учебного рейса') source.textContent = 'Прогноз погоды для учебного рейса';
    return;
  }

  if (mvpForecastState.kind === 'error') {
    if (weather.textContent !== 'Прогноз недоступен') weather.textContent = 'Прогноз недоступен';
    if (note.textContent !== mvpForecastState.message) note.textContent = mvpForecastState.message;
    return;
  }

  const forecast = mvpForecastState.data;
  const explanation = `${forecast.risk_label}. ${forecast.recommendation} Рейс в карточке - учебный пример, прогноз не подтверждает его статус.`;
  if (weather.textContent !== forecast.signal) weather.textContent = forecast.signal;
  if (note.textContent !== explanation) note.textContent = explanation;
  if (source) {
    const date = new Date(`${forecast.forecast_valid_for}T12:00:00`);
    const dateLabel = Number.isNaN(date.getTime()) ? '' : new Intl.DateTimeFormat('ru-RU', {day: 'numeric', month: 'long'}).format(date);
    const sourceText = `${dateLabel ? `${dateLabel} · ` : ''}${forecast.source_status === 'LIVE' ? 'погодный прогноз' : 'прогноз пока недоступен'}`;
    if (source.textContent !== sourceText) source.textContent = sourceText;
  }
}

function markMvpFlightSimulation() {
  const results = document.querySelector('#app[data-page="10"] .scheduleResultsGrid');
  if (results) {
    // The live schedule renderer supplies its own source and limitations, even
    // when the response is partial, empty or temporarily unavailable.
    if (results.dataset.source === 'schedule') return;
    if (results.nextElementSibling?.classList.contains('scheduleDataNotice')) return;
    const notice = document.createElement('small');
    notice.className = 'flightDataNotice scheduleDataNotice';
    notice.textContent = 'Учебные примеры рейсов. Статус не подтверждается в реальном времени.';
    results.after(notice);
    return;
  }
  const card = document.querySelector('.flightCard');
  if (!card || card.querySelector('.flightDataNotice')) return;
  const note = document.createElement('small');
  note.className = 'flightDataNotice';
  note.textContent = 'Учебный пример рейса. Статус не подтверждается в реальном времени.';
  card.append(note);
}

async function loadMvpForecast() {
  mvpForecastState = {kind: 'loading'};
  showMvpForecast();
  try {
    const response = await fetch('/api/mvp/forecast?flight_id=S7-3007&departure_date=2026-12-25');
    if (!response.ok) throw new Error('Сервер прогноза не ответил.');
    const forecast = await response.json();
    if (!['LIVE', 'NOT_YET_AVAILABLE', 'UNAVAILABLE'].includes(forecast.source_status)) throw new Error('Источник прогноза не подтверждён.');
    if (forecast.flight_data_status !== 'SIMULATED') throw new Error('Источник расписания не подтверждён.');
    mvpForecastState = {kind: 'ready', data: forecast};
  } catch (error) {
    const message = error instanceof TypeError ? 'Сервер прогноза недоступен.' : error.message;
    mvpForecastState = {kind: 'error', message: `${message} Попробуйте позже.`};
  }
  showMvpForecast();
}

function showMvpPolicy() {
  if (!mvpPolicy || page !== 4) return;
  const confirmation = document.querySelector('.confirmation');
  if (!confirmation) return;
  const status = document.createElement('p');
  status.textContent = `Учебный полис № ${mvpPolicy.policy_id} сохранён локально. Действующий страховой договор не оформлен.`;
  confirmation.append(status);
}

function showMvpPolicyNumber() {
  if (!mvpPolicy) return;
  document.querySelectorAll('#app p, #app button, #app h1').forEach(element => {
    if (element.textContent.includes('№ 001')) {
      element.textContent = element.textContent.replace('№ 001', `№ ${mvpPolicy.policy_id}`);
    }
  });
}

function showMvpPurchaseError(message) {
  const button = document.getElementById('demoCheckoutSubmit') || [...document.querySelectorAll('#app button')].find(item => item.textContent.trim() === 'Продолжить');
  if (!button) return;
  let status = document.getElementById('mvp-purchase-error');
  if (!status) {
    status = document.createElement('p');
    status.id = 'mvp-purchase-error';
    status.setAttribute('role', 'alert');
    button.after(status);
  }
  status.textContent = message;
}

async function completeMvpPurchase() {
  if (!document.getElementById('c1')?.checked || !document.getElementById('c2')?.checked) {
    showMvpPurchaseError('Отметьте оба демо-согласия.');
    return;
  }
  if (!insured) {
    paid = true;
    policy = false;
    go(4);
    return;
  }

  const button = [...document.querySelectorAll('#app button')].find(item => item.textContent.trim() === 'Продолжить');
  if (button) button.disabled = true;
  mvpBookingId ??= crypto.randomUUID();

  try {
    const response = await fetch('/api/mvp/policies', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        booking_id: mvpBookingId,
        flight_id: 'S7-3007',
        departure_date: '2026-12-25',
        plan_id: plan,
        consent: true
      })
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || 'Не удалось сохранить учебный полис.');
    if (!result.policy_id || result.plan_id !== plan) throw new Error('Ответ сервера не соответствует выбранному тарифу.');
    mvpPolicy = result;
    paid = true;
    policy = true;
    go(4);
  } catch (error) {
    const message = error instanceof TypeError ? 'Сервер недоступен. Полис не сохранён.' : error.message;
    showMvpPurchaseError(`${message} Попробуйте ещё раз.`);
    if (button) button.disabled = false;
  }
}

function showMvpClaimResult(amount, explanation, canContinue) {
  if (page !== 14) return;
  const amountElement = document.getElementById('amount');
  const formulaElement = document.getElementById('formula');
  const claimButton = document.getElementById('claimBtn');
  if (!amountElement || !formulaElement || !claimButton) return;
  amountElement.textContent = amount === null ? '—' : typeof amount === 'string' ? amount : `${amount.toLocaleString('ru-RU')} ₽`;
  formulaElement.textContent = explanation;
  claimButton.disabled = !canContinue;
}

async function requestMvpClaimPreview() {
  if (page !== 14) return;
  const requestId = ++mvpClaimRequestId;
  window.mvpClaimAmount = 0;
  mvpClaimPreview = null;
  mvpClaimPreviewRequest = null;
  mvpClaimSubmissionId = null;
  showMvpClaimResult(null, 'Проверяем учебные условия…', false);
  if (!mvpPolicy) {
    showMvpClaimResult(null, 'Учебный полис не найден в этой сессии.', false);
    return;
  }

  try {
    const previewRequest = {
      policy_id: mvpPolicy.policy_id,
      event_type: eventType === 'cancel' ? 'cancel' : 'delay',
      delay_hours: hours,
      expenses_rub: expenses,
      carrier_confirmed: Boolean(document.getElementById('mvp-carrier-evidence')?.checked),
      expense_documents: Boolean(document.getElementById('mvp-expense-evidence')?.checked)
    };
    const response = await fetch('/api/mvp/claims/preview', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(previewRequest)
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || 'Расчёт недоступен.');
    if (requestId !== mvpClaimRequestId || page !== 14) return;
    mvpClaimPreview = result;
    mvpClaimPreviewRequest = previewRequest;
    window.mvpClaimAmount = result.amount_rub;
    const citations = result.citations.map(item => `${item.rule_id}: ${item.text}`).join(' ');
    showMvpClaimResult(result.amount_rub, `${result.explanation} ${citations}`, result.status === 'ELIGIBLE' && result.amount_rub > 0);
  } catch (error) {
    if (requestId !== mvpClaimRequestId || page !== 14) return;
    const message = error instanceof TypeError ? 'Сервер расчёта недоступен.' : error.message;
    showMvpClaimResult(null, `${message} Попробуйте позже.`, false);
  }
}

function showMvpClaimSubmissionError(message) {
  const button = document.getElementById('mvp-claim-submit');
  if (!button) return;
  let status = document.getElementById('mvp-claim-error');
  if (!status) {
    status = document.createElement('p');
    status.id = 'mvp-claim-error';
    status.setAttribute('role', 'alert');
    button.after(status);
  }
  status.textContent = message;
}

async function submitMvpClaim() {
  if (!mvpPolicy || !mvpClaimPreviewRequest || mvpClaimPreview?.status !== 'ELIGIBLE') {
    showMvpClaimSubmissionError('Сначала получите положительный предварительный расчёт.');
    return;
  }
  const button = document.getElementById('mvp-claim-submit');
  if (button) button.disabled = true;
  mvpClaimSubmissionId ??= crypto.randomUUID();
  const comment = document.querySelector('#app input[placeholder="Дополнительная информация"]')?.value.trim() || '';
  try {
    const response = await fetch('/api/mvp/claims', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({...mvpClaimPreviewRequest, submission_id: mvpClaimSubmissionId, comment})
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || 'Не удалось сохранить учебное заявление.');
    if (!result.claim_id || result.policy_id !== mvpPolicy.policy_id) throw new Error('Сервер вернул неверные данные заявления.');
    mvpSavedClaim = result;
    submitted = true;
    go(8);
  } catch (error) {
    const message = error instanceof TypeError ? 'Сервер недоступен. Заявление не сохранено.' : error.message;
    showMvpClaimSubmissionError(`${message} Попробуйте ещё раз.`);
    if (button) button.disabled = false;
  }
}

function setupMvpClaimSubmission() {
  if (page !== 7 || document.getElementById('mvp-claim-submit')) return;
  const button = [...document.querySelectorAll('#app button')].find(item => item.textContent.trim() === 'Отправить демо-заявление');
  if (!button) return;
  button.id = 'mvp-claim-submit';
  button.removeAttribute('onclick');
  button.addEventListener('click', submitMvpClaim);
  button.disabled = mvpClaimPreview?.status !== 'ELIGIBLE';
  const fileInput = document.querySelector('#app input[type="file"]');
  const fileRow = fileInput?.closest('p');
  if (fileRow) fileRow.textContent = 'Файл в учебной версии не загружается. Подтверждение события отмечено на шаге расчёта.';
  const intro = document.querySelector('#app section p');
  if (intro) intro.textContent = 'Проверьте данные учебного полиса и события перед сохранением заявления.';
}

function showMvpClaimReceipt() {
  if (page !== 8 || !mvpSavedClaim) return;
  const paragraphs = document.querySelectorAll('#app section p');
  const number = [...paragraphs].find(item => item.textContent.includes('DEMO-001'));
  if (number) number.textContent = `Учебное заявление № ${mvpSavedClaim.claim_id}`;
  const status = [...paragraphs].find(item => item.textContent.startsWith('Статус:'));
  const statusText = 'Статус: сохранено локально для демонстрации. Окончательная выплата не определена.';
  if (status && status.textContent !== statusText) status.textContent = statusText;
}

function setupMvpClaimPreview() {
  if (page !== 14 || document.getElementById('mvp-evidence')) return;
  const formula = document.getElementById('formula');
  if (!formula) return;

  const evidence = document.createElement('div');
  evidence.id = 'mvp-evidence';
  evidence.innerHTML = '<label><input id="mvp-carrier-evidence" type="checkbox"> Есть подтверждение события от перевозчика (демо)</label>';
  if (eventType === 'cancel') {
    evidence.innerHTML += '<label><input id="mvp-expense-evidence" type="checkbox"> Есть документы о невозвратных расходах (демо)</label>';
  }
  formula.before(evidence);
  evidence.querySelectorAll('input').forEach(input => input.addEventListener('change', requestMvpClaimPreview));
  const card = document.querySelector('.calcCard');
  const policyLabel = [...(card?.querySelectorAll('p') || [])].find(item => item.textContent.includes('Полис № 001'));
  if (policyLabel && mvpPolicy) policyLabel.textContent = `Учебный полис № ${mvpPolicy.policy_id} · ${planName()}`;
  requestMvpClaimPreview();
}

function setupMvpAssistantUi() {
  if (!chat) return;
  const panel = document.querySelector('.floatingChat');
  if (!panel) return;
  const title = panel.querySelector('.chathead b');
  if (title) title.textContent = 'Помощник СпасибоТревел';
  const hint = panel.querySelector('.chathead div small');
  const consent = panel.querySelector('#externalAiConsent');
  const unavailable = mvpAssistantStatus === 'ready' && !mvpAssistantConfigured || mvpAssistantStatus === 'unavailable';
  if (consent) {
    consent.disabled = unavailable;
    if (unavailable) { consent.checked = false; aiConsent = false; }
  }
  if (hint) hint.textContent = unavailable ? 'GigaChat недоступен. Отвечаю по правилам проекта.'
    : consent?.checked ? 'GigaChat включён. Если модель недоступна, ответим по данным проекта.'
    : 'Локальные ответы. GigaChat можно включить ниже.';
  const footer = [...panel.querySelectorAll('small')].at(-1);
  if (footer) {
    footer.textContent = 'Чаты хранятся в этом браузере. Не пишите паспорт и контакты.';
  }
}

async function loadMvpAssistantStatus() {
  try {
    const response = await fetch('/api/mvp/assistant/status');
    if (!response.ok) throw new Error('unavailable');
    const status = await response.json();
    mvpAssistantConfigured = status.gigachat_configured === true;
    mvpAssistantStatus = 'ready';
  } catch {
    mvpAssistantConfigured = false;
    mvpAssistantStatus = 'unavailable';
  }
  setupMvpAssistantUi();
}

async function askMvpAssistant(turn = {}) {
  const field = document.getElementById('msg');
  const question = field?.value.trim();
  if (!question) return;
  history.push({ai: false, text: question, contextKey:turn.contextKey});
  const lower = question.toLowerCase();
  const reportedEvent = reportedEventFromQuestion(question);
  if (reportedEvent) eventType = reportedEvent;
  const delayHours = reportedEvent === 'delay' ? Number(lower.match(/(\d+)\s*час/)?.[1] || 0) : 0;
  if (delayHours) hours = Math.min(72, delayHours);
  const placeholder = {ai: true, pending:true, contextKey:turn.contextKey, text: 'Проверяю учебные условия…'};
  history.push(placeholder);
  render();

  try {
    const response = await fetch('/api/mvp/assistant', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        question,
        history: turn.turns || history.slice(0, -2).slice(-8).map(item => ({role: item.ai ? 'assistant' : 'user', content: item.text.replace(/^Ответ\n/, '')})),
        policy_id: turn.trip ? mvpPolicy?.policy_id || null : null,
        product_id: turn.product || null,
        trip_context: window.currentAssistantTripContext?.() || null,
        external_ai_consent: typeof aiConsent !== 'undefined' && aiConsent
      })
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || 'Не удалось получить ответ помощника.');
    placeholder.text = `Ответ\n${result.answer}`;
    placeholder.mode = result.mode || 'LOCAL';
    placeholder.reason=result.mode_reason;
    placeholder.sources = result.citations.filter(item => item.rule_id === 'WEB-OFFICIAL').map(item => ({source_document: item.source_document, title: item.text.split(':').slice(1).join(':').split('. ')[0], checked: new Date().toISOString().slice(0, 10)}));
  } catch (error) {
    const message = error instanceof TypeError ? 'Сервер помощника недоступен.' : error.message;
    placeholder.text = `${message} Попробуйте позже.`;
    placeholder.failedQuestion = question;
  }
  placeholder.pending=false;
  if (chat) render();
}

function reportedEventFromQuestion(question) {
  const text = question.toLowerCase().replaceAll('ё', 'е');
  if (/\bесли\b|\bмогут ли\b|\bможет ли\b|\bбудет ли\b|\bчто будет\b|\bкакие есть причины\b/.test(text)) return null;
  if (/(?:мой|наш)\s+рейс.{0,40}отмен|у меня.{0,40}рейс.{0,40}отмен/.test(text)) return 'cancel';
  if (/(?:(?:мой|наш)\s+рейс.{0,40}(?:задерж|опозд)|(?:задерж|опозд)\w*.{0,40}(?:мой|наш)\s+рейс|у меня.{0,40}(?:задерж|опозд)\w*)/.test(text)) return 'delay';
  if (/(?:мой|наш)\s+(?:багаж|чемодан).{0,30}(?:потер|пропал)|(?:потер|пропал)\w*.{0,30}(?:мой|наш)\s+(?:багаж|чемодан)/.test(text)) return 'baggage';
  return null;
}

greeting = function () {
  return 'Чем помочь с поездкой или учебной страховкой?';
};

const mvpOriginalGo = go;
go = function (nextPage) {
  if (nextPage === 7 && (mvpClaimPreview?.status !== 'ELIGIBLE' || mvpClaimPreviewRequest?.event_type !== eventType)) {
    mvpOriginalGo(14);
    return;
  }
  mvpOriginalGo(nextPage);
  if (nextPage === 1 && !mvpForecastState) loadMvpForecast();
};

const mvpApp = document.getElementById('app');
if (mvpApp) {
  new MutationObserver(() => {
    showMvpForecast();
    showMvpPolicy();
    showMvpPolicyNumber();
    setupMvpClaimPreview();
    setupMvpClaimSubmission();
    showMvpClaimReceipt();
    setupMvpAssistantUi();
    markMvpFlightSimulation();
  }).observe(mvpApp, {childList: true});
}

loadMvpAssistantStatus();
