/* Страховой виджет: вопрос помощнику (POST /api/assistant) и расчёт выплаты (POST /api/calc).
   Подключение: <div id="insurance-widget"></div> и <script src="widget/widget.js" defer></script>.
   Решение и сумму считает код по правилам полиса, модель ИИ в расчёте не участвует. */
(function () {
  'use strict';

  const root = document.getElementById('insurance-widget');
  if (!root) return;

  const ASSISTANT_TIMEOUT = 45000;
  const CALC_TIMEOUT = 10000;
  const STORAGE_KEY = 'iw-policy';
  const SYMBOLS = { RUB: '₽', EUR: '€', USD: '$' };
  const DECISIONS = {
    APPROVE_CONDITIONAL: { title: 'Выплата рассчитана', note: 'Условно, после проверки документов', tone: 'ok' },
    DENY: { title: 'Выплата не положена', note: '', tone: 'no' },
    NEED_INFO: { title: 'Не хватает данных', note: 'Сумму посчитать пока нельзя', tone: 'wait' },
    MANUAL_REVIEW: { title: 'Нужна ручная проверка', note: 'Автоматического решения нет', tone: 'wait' }
  };
  const MISSING = {
    delay_minutes: 'время задержки',
    carrier_confirmation: 'подтверждение задержки от перевозчика',
    receipts_present: 'оплаченные счета',
    expenses_by_hour: 'суммы расходов по часам'
  };

  const state = {
    models: [],
    selected: null,
    history: [],
    lastQuestion: '',
    busy: false
  };

  root.innerHTML = `
    <section class="iw" aria-labelledby="iw-title">
      <header class="iw-head">
        <span class="iw-mark" aria-hidden="true">✓</span>
        <div>
          <p class="iw-eyebrow">Страховой помощник · учебный прототип</p>
          <h2 id="iw-title">Вопрос по полису и расчёт выплаты</h2>
        </div>
      </header>
      <div class="iw-tabs" role="tablist" aria-label="Разделы виджета">
        <button type="button" role="tab" id="iw-tab-ask" aria-controls="iw-panel-ask" aria-selected="true">Вопрос помощнику</button>
        <button type="button" role="tab" id="iw-tab-calc" aria-controls="iw-panel-calc" aria-selected="false" tabindex="-1">Полис и выплата</button>
      </div>

      <div id="iw-panel-ask" role="tabpanel" aria-labelledby="iw-tab-ask" class="iw-panel">
        <div id="iw-log" class="iw-log" aria-live="polite">
          <p class="iw-empty">Спросите, что покрывает полис, как считается выплата или какие нужны документы.</p>
        </div>
        <div class="iw-chips" id="iw-chips">
          <button type="button" data-q="Что покрывает демополис?">Что покрывает демополис?</button>
          <button type="button" data-q="Как рассчитывается выплата?">Как рассчитывается выплата?</button>
          <button type="button" data-q="Какие документы нужны для обращения?">Какие документы нужны?</button>
        </div>
        <form id="iw-ask-form" class="iw-ask" novalidate>
          <label class="iw-sr" for="iw-question">Ваш вопрос о полисе</label>
          <textarea id="iw-question" rows="2" maxlength="1000" placeholder="Например: что будет, если рейс задержат на 5 часов?"></textarea>
          <button id="iw-send" type="submit" class="iw-btn">Отправить</button>
        </form>
        <p id="iw-ask-hint" class="iw-hint" role="status"></p>
      </div>

      <div id="iw-panel-calc" role="tabpanel" aria-labelledby="iw-tab-calc" class="iw-panel" hidden>
        <p class="iw-lead">Сравните условия и выберите полис. Сумму посчитает код по правилам выбранного полиса.</p>
        <div id="iw-models" class="iw-models" role="radiogroup" aria-label="Выбор полиса"></div>
        <form id="iw-calc-form" class="iw-calc" novalidate hidden>
          <h3 id="iw-calc-title">Расчёт выплаты</h3>
          <div id="iw-examples" class="iw-chips" aria-label="Примеры"></div>
          <fieldset class="iw-delay">
            <legend>Фактическая задержка вылета</legend>
            <label>Часы <input id="iw-hours" type="number" inputmode="numeric" min="0" max="500" step="1" placeholder="0"></label>
            <label>Минуты <input id="iw-minutes" type="number" inputmode="numeric" min="0" max="59" step="1" placeholder="0"></label>
          </fieldset>
          <label class="iw-check"><input id="iw-carrier" type="checkbox"> Есть подтверждение задержки от перевозчика</label>
          <div id="iw-expense-block" class="iw-expense" hidden>
            <label class="iw-check"><input id="iw-receipts" type="checkbox"> Есть оплаченные счета</label>
            <label>Расходы за каждый оплачиваемый час, <span id="iw-expense-cur">USD</span>
              <input id="iw-expense" type="number" inputmode="decimal" min="0" step="0.01" placeholder="0"></label>
          </div>
          <details class="iw-more">
            <summary>Дополнительные условия</summary>
            <label class="iw-check"><input id="iw-active" type="checkbox" checked> Полис оплачен и действует</label>
            <label class="iw-check"><input id="iw-covered" type="checkbox" checked> Причина задержки входит в покрытие</label>
          </details>
          <button id="iw-calc-send" type="submit" class="iw-btn">Рассчитать</button>
        </form>
        <div id="iw-calc-out" class="iw-out" aria-live="polite"></div>
      </div>
    </section>`;

  const $ = selector => root.querySelector(selector);
  const log = $('#iw-log');
  const askForm = $('#iw-ask-form');
  const question = $('#iw-question');
  const sendButton = $('#iw-send');
  const askHint = $('#iw-ask-hint');
  const modelsBox = $('#iw-models');
  const calcForm = $('#iw-calc-form');
  const calcOut = $('#iw-calc-out');
  const calcSend = $('#iw-calc-send');

  /* ---------- вкладки ---------- */

  const tabs = [$('#iw-tab-ask'), $('#iw-tab-calc')];
  function showTab(index) {
    tabs.forEach((tab, i) => {
      const on = i === index;
      tab.setAttribute('aria-selected', String(on));
      tab.tabIndex = on ? 0 : -1;
      $('#' + tab.getAttribute('aria-controls')).hidden = !on;
    });
    if (index === 1 && !state.models.length) loadModels();
  }
  tabs.forEach((tab, i) => {
    tab.addEventListener('click', () => showTab(i));
    tab.addEventListener('keydown', event => {
      if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft') return;
      const next = event.key === 'ArrowRight' ? (i + 1) % tabs.length : (i - 1 + tabs.length) % tabs.length;
      showTab(next);
      tabs[next].focus();
    });
  });

  /* ---------- запросы ---------- */

  class RequestError extends Error {
    constructor(message, kind, status) { super(message); this.kind = kind; this.status = status; }
  }

  function detailText(data) {
    if (!data || !data.detail) return '';
    if (typeof data.detail === 'string') return data.detail;
    return 'Проверьте введённые данные.';
  }

  async function request(path, options, timeout) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeout);
    try {
      const response = await fetch(path, { ...options, signal: controller.signal });
      let data = null;
      try { data = await response.json(); } catch { data = null; }
      if (!response.ok) {
        throw new RequestError(detailText(data) || `Сервер ответил с ошибкой ${response.status}.`, 'http', response.status);
      }
      if (!data) throw new RequestError('Сервер вернул пустой ответ.', 'http');
      return data;
    } catch (error) {
      if (error instanceof RequestError) throw error;
      if (error.name === 'AbortError') throw new RequestError('Сервер слишком долго не отвечает.', 'timeout');
      throw new RequestError('Нет связи с сервером.', 'network');
    } finally {
      clearTimeout(timer);
    }
  }

  const post = (path, body, timeout) => request(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body)
  }, timeout);

  /* ---------- вопрос помощнику ---------- */

  function scrollLog() { log.scrollTop = log.scrollHeight; }

  function bubble(role, text) {
    const empty = log.querySelector('.iw-empty');
    if (empty) empty.remove();
    const item = document.createElement('article');
    item.className = `iw-bubble iw-${role}`;
    const p = document.createElement('p');
    p.textContent = text;
    item.append(p);
    log.append(item);
    scrollLog();
    return item;
  }

  function safeUrl(value) {
    try {
      const url = new URL(value, location.href);
      return /^https?:$/.test(url.protocol) ? url.href : '';
    } catch { return ''; }
  }

  function renderAnswer(result) {
    const item = bubble('assistant', result.answer);
    if (result.source) {
      const small = document.createElement('small');
      small.textContent = result.source;
      item.append(small);
    }
    const link = result.link && typeof result.link === 'object' ? result.link : null;
    const href = link ? safeUrl(link.url) : '';
    if (href) {
      const a = document.createElement('a');
      a.href = href;
      a.textContent = link.title || 'Подробнее';
      a.target = '_blank';
      a.rel = 'noopener noreferrer';
      a.className = 'iw-link';
      item.append(a);
    }
  }

  function renderAskError(message) {
    const item = bubble('error', message);
    const retry = document.createElement('button');
    retry.type = 'button';
    retry.className = 'iw-btn iw-btn-light';
    retry.textContent = 'Отправить ещё раз';
    retry.addEventListener('click', () => {
      item.remove();
      ask(state.lastQuestion, { repeat: true });
    });
    item.append(retry);
    retry.focus();
  }

  function setAskBusy(busy) {
    state.busy = busy;
    sendButton.disabled = busy;
    question.disabled = busy;
    for (const chip of root.querySelectorAll('#iw-chips button')) chip.disabled = busy;
    sendButton.textContent = busy ? 'Отправляем…' : 'Отправить';
  }

  async function ask(text, { repeat = false } = {}) {
    if (state.busy) return;
    state.lastQuestion = text;
    if (!repeat) bubble('user', text);
    setAskBusy(true);
    const wait = bubble('wait', 'Ждём ответ помощника…');
    wait.setAttribute('role', 'status');
    askHint.textContent = '';
    try {
      const body = { question: text, history: state.history.slice(-12) };
      if (state.selected) body.policy_id = state.selected;
      const result = await post('/api/assistant', body, ASSISTANT_TIMEOUT);
      if (typeof result.answer !== 'string' || !result.answer) throw new RequestError('Сервер не вернул текст ответа.', 'http');
      wait.remove();
      if (!repeat) state.history.push({ role: 'user', content: text });
      state.history.push({ role: 'assistant', content: result.answer, topic: result.topic || undefined });
      renderAnswer(result);
      question.value = '';
    } catch (error) {
      wait.remove();
      renderAskError(error.kind === 'network'
        ? 'Не удалось связаться с сервером. Проверьте, что он запущен, и попробуйте ещё раз.'
        : error.message);
    } finally {
      setAskBusy(false);
      if (!log.querySelector('.iw-error')) question.focus();
    }
  }

  askForm.addEventListener('submit', event => {
    event.preventDefault();
    const text = question.value.trim();
    if (!text) {
      askHint.textContent = 'Введите вопрос.';
      question.focus();
      return;
    }
    ask(text);
  });
  question.addEventListener('keydown', event => {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      askForm.requestSubmit();
    }
  });
  $('#iw-chips').addEventListener('click', event => {
    const button = event.target.closest('button[data-q]');
    if (!button || state.busy) return;
    question.value = button.dataset.q;
    askForm.requestSubmit();
  });

  /* ---------- сравнение полисов ---------- */

  async function loadModels() {
    modelsBox.textContent = 'Загружаем условия…';
    let list = null;
    try {
      list = (await request('/api/models', {}, CALC_TIMEOUT)).models;
    } catch {
      try {
        const data = await request('terms/demo_models.json', {}, CALC_TIMEOUT);
        state.offlineModels = data.models;
        list = Object.entries(data.models)
          .filter(([, model]) => model.mode !== 'LIVE_GUARD' && model.card)
          .map(([policy_id, model]) => ({ policy_id, version: model.version, kind: model.kind, currency: model.currency, ...model.card }));
      } catch {
        list = null;
      }
    }
    if (!list || !list.length) {
      modelsBox.textContent = '';
      const message = document.createElement('p');
      message.className = 'iw-error-text';
      message.textContent = 'Не удалось загрузить условия полисов.';
      const retry = document.createElement('button');
      retry.type = 'button';
      retry.className = 'iw-btn iw-btn-light';
      retry.textContent = 'Повторить';
      retry.addEventListener('click', loadModels);
      modelsBox.append(message, retry);
      return;
    }
    state.models = list;
    renderModels();
    let saved = null;
    try { saved = sessionStorage.getItem(STORAGE_KEY); } catch { saved = null; }
    if (saved && list.some(model => model.policy_id === saved)) selectModel(saved, false);
  }

  function renderModels() {
    modelsBox.textContent = '';
    for (const model of state.models) {
      const label = document.createElement('label');
      label.className = 'iw-model';
      const radio = document.createElement('input');
      radio.type = 'radio';
      radio.name = 'iw-policy';
      radio.value = model.policy_id;
      radio.addEventListener('change', () => selectModel(model.policy_id, true));
      const body = document.createElement('span');
      body.className = 'iw-model-body';
      const title = document.createElement('strong');
      title.textContent = model.title;
      const kind = document.createElement('em');
      kind.textContent = model.kind_label;
      body.append(title, kind);
      for (const [name, key] of [['Когда платят', 'threshold'], ['Как считается', 'formula'], ['Лимит', 'limit']]) {
        const row = document.createElement('span');
        row.className = 'iw-row';
        const dt = document.createElement('b');
        dt.textContent = name;
        const dd = document.createElement('span');
        dd.textContent = model[key];
        row.append(dt, dd);
        body.append(row);
      }
      label.append(radio, body);
      modelsBox.append(label);
    }
  }

  function currentModel() {
    return state.models.find(model => model.policy_id === state.selected) || null;
  }

  function selectModel(policyId, announce) {
    state.selected = policyId;
    try { sessionStorage.setItem(STORAGE_KEY, policyId); } catch { /* режим без хранилища */ }
    for (const radio of modelsBox.querySelectorAll('input')) radio.checked = radio.value === policyId;
    for (const label of modelsBox.querySelectorAll('.iw-model')) {
      label.classList.toggle('is-selected', label.querySelector('input').value === policyId);
    }
    const model = currentModel();
    $('#iw-calc-title').textContent = `Расчёт выплаты · ${model.title}`;
    calcForm.hidden = false;
    $('#iw-expense-block').hidden = model.kind !== 'EXPENSE_BASED';
    $('#iw-expense-cur').textContent = model.currency;
    renderExamples(model);
    calcOut.textContent = '';
    if (announce) {
      root.dispatchEvent(new CustomEvent('insurance:policy-selected', { detail: { policy_id: policyId }, bubbles: true }));
    }
  }

  /* ---------- калькулятор ---------- */

  function renderExamples(model) {
    const box = $('#iw-examples');
    box.textContent = '';
    for (const example of model.examples || []) {
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = example.label;
      button.addEventListener('click', () => fillExample(example));
      box.append(button);
    }
  }

  function fillExample(example) {
    const minutes = example.delay_minutes;
    $('#iw-hours').value = minutes === null || minutes === undefined ? '' : Math.floor(minutes / 60);
    $('#iw-minutes').value = minutes === null || minutes === undefined ? '' : minutes % 60;
    $('#iw-carrier').checked = Boolean(example.carrier_confirmation);
    $('#iw-receipts').checked = Boolean(example.receipts_present);
    $('#iw-expense').value = example.expense_per_hour ?? '';
    calcForm.requestSubmit();
  }

  function readDelay() {
    const hours = $('#iw-hours').value.trim();
    const minutes = $('#iw-minutes').value.trim();
    if (hours === '' && minutes === '') return { value: null };
    const h = hours === '' ? 0 : Number(hours);
    const m = minutes === '' ? 0 : Number(minutes);
    if (!Number.isInteger(h) || !Number.isInteger(m) || h < 0 || m < 0 || m > 59 || h > 500) {
      return { error: 'Часы и минуты — целые числа, минут не больше 59.' };
    }
    return { value: h * 60 + m };
  }

  function buildPayload(delay, firstPaidHour) {
    const payload = {
      policy_id: state.selected,
      delay_minutes: delay,
      carrier_confirmation: $('#iw-carrier').checked,
      policy_active: $('#iw-active').checked,
      cause_covered: $('#iw-covered').checked
    };
    const model = currentModel();
    if (model && model.kind === 'EXPENSE_BASED') {
      payload.receipts_present = $('#iw-receipts').checked;
      const raw = $('#iw-expense').value.trim();
      if (delay !== null && raw !== '' && Number(raw) >= 0) {
        const hours = Math.floor(delay / 60);
        const expenses = {};
        for (let hour = firstPaidHour; hour <= hours; hour += 1) expenses[String(hour)] = Number(raw);
        payload.expenses_by_hour = expenses;
      }
    }
    return payload;
  }

  function calcInBrowser(payload) {
    const engine = window.ClaimsEngine;
    const models = state.offlineModels;
    if (!engine || !models) throw new RequestError('Расчёт сейчас недоступен.', 'network');
    const { policy_id: policyId, ...fields } = payload;
    const inputs = { ...engine.buildInputs(fields.delay_minutes, fields.carrier_confirmation), ...fields };
    return { ...engine.evaluateClaim(policyId, inputs, models), offline: true };
  }

  async function loadOfflineModels() {
    if (state.offlineModels) return;
    const data = await request('terms/demo_models.json', {}, CALC_TIMEOUT);
    state.offlineModels = data.models;
  }

  function money(amount, currency) {
    const text = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 }).format(amount);
    return `${text} ${SYMBOLS[currency] || currency || ''}`.trim();
  }

  function renderCalc(result) {
    calcOut.textContent = '';
    const view = DECISIONS[result.decision] || { title: result.decision, note: '', tone: 'wait' };
    const card = document.createElement('article');
    card.className = `iw-result iw-${view.tone}`;
    const head = document.createElement('div');
    head.className = 'iw-result-head';
    const title = document.createElement('strong');
    title.textContent = view.title;
    head.append(title);
    if (view.note) {
      const note = document.createElement('span');
      note.textContent = view.note;
      head.append(note);
    }
    card.append(head);

    const sum = document.createElement('p');
    sum.className = 'iw-sum';
    sum.textContent = result.decision === 'APPROVE_CONDITIONAL' ? money(result.amount, result.currency) : '—';
    card.append(sum);

    if (result.missing && result.missing.length) {
      const p = document.createElement('p');
      p.textContent = 'Чтобы посчитать, нужно: ' + result.missing.map(key => MISSING[key] || key).join(', ') + '.';
      card.append(p);
    }
    if (result.steps && result.steps.length) {
      const ol = document.createElement('ol');
      ol.className = 'iw-steps';
      for (const step of result.steps) {
        const li = document.createElement('li');
        li.textContent = step;
        ol.append(li);
      }
      card.append(ol);
    }
    const foot = document.createElement('small');
    const basis = result.basis && result.basis.length ? `Основание: ${result.basis.join('; ')}. ` : '';
    foot.textContent = `${basis}${result.limitation || ''}${result.offline ? ' Расчёт выполнен в браузере, сервер недоступен.' : ''}`;
    card.append(foot);
    calcOut.append(card);
  }

  function renderCalcError(message) {
    calcOut.textContent = '';
    const box = document.createElement('div');
    box.className = 'iw-result iw-no';
    const p = document.createElement('p');
    p.textContent = message;
    const retry = document.createElement('button');
    retry.type = 'button';
    retry.className = 'iw-btn iw-btn-light';
    retry.textContent = 'Повторить';
    retry.addEventListener('click', () => calcForm.requestSubmit());
    box.append(p, retry);
    calcOut.append(box);
  }

  calcForm.addEventListener('submit', async event => {
    event.preventDefault();
    if (!state.selected) return;
    const delay = readDelay();
    if (delay.error) {
      renderCalcError(delay.error);
      return;
    }
    const payload = buildPayload(delay.value, currentModel().first_paid_hour || 5);
    calcSend.disabled = true;
    calcSend.textContent = 'Считаем…';
    calcOut.textContent = 'Считаем…';
    try {
      let result;
      try {
        result = await post('/api/calc', payload, CALC_TIMEOUT);
      } catch (error) {
        const noRoute = error.status === 404 || error.status === 405; // сервер без /api/calc
        if (error.kind !== 'network' && error.kind !== 'timeout' && !noRoute) throw error;
        await loadOfflineModels();
        result = calcInBrowser(payload);
      }
      renderCalc(result);
    } catch (error) {
      renderCalcError(error.kind === 'network' ? 'Не удалось выполнить расчёт. Проверьте соединение.' : error.message);
    } finally {
      calcSend.disabled = false;
      calcSend.textContent = 'Рассчитать';
    }
  });

  window.InsuranceWidget = {
    get selectedPolicy() { return state.selected; },
    open(tab) { showTab(tab === 'calc' ? 1 : 0); }
  };
})();
