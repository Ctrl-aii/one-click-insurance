(() => {
  const previousRender = render;
  let draft = null;
  let hasCalculated = false;

  render = function () {
    previousRender();
    if (page !== 14) return;
    renderCalculatorPage();
    setupMvpClaimPreview();
  };

  function initialDraft() {
    return {
      delayMinutes: null,
      carrierProof: false
    };
  }

  function renderCalculatorPage() {
    draft ||= initialDraft();
    const activePlan = mvpPolicy?.product_id || mvpPolicy?.plan_id || plan;
    const productNames = {'ALFA-SR': 'АльфаТревел Классик C', 'EVRO-SR': 'Евроинс Туристическое Страхование', basic: 'Базовая учебная модель', extended: 'Расширенная учебная модель'};
    const productPrices = {'ALFA-SR': 133, basic: 390, extended: 790};
    const productName = mvpPolicy?.product?.name || productNames[activePlan] || planName();
    const premium = activePlan === 'EVRO-SR' ? null : Number(mvpPolicy?.price_rub) || productPrices[activePlan] || price();
    const premiumLabel = premium == null ? 'Цена не подтверждена' : `${premium.toLocaleString('ru-RU')} ₽`;
    const eventNames = {delay: 'задержка рейса', cancel: 'отмена рейса', baggage: 'багаж'};
    const eventName = eventNames[eventType] || eventNames.delay;
    const currentResult = hasCalculated && requestMatchesDraft() ? mvpClaimPreview : null;
    const productId = activePlan;
    const isAlfa = productId === 'ALFA-SR';
    const isEvro = productId === 'EVRO-SR';
    const threshold = isAlfa ? 'Строго больше 4 часов' : 'От 4 часов включительно';
    const formula = isAlfa
      ? '1 250 ₽ за каждый полный час после первых 3 часов'
      : isEvro
        ? 'Сумма в рублях не подтверждена, автоматический расчёт отключён'
        : '1 000 ₽ за каждый полный час, максимум 10 000 ₽';
    const limit = isAlfa ? '15 000 ₽' : isEvro ? 'Не подтверждён' : '10 000 ₽';

    app.innerHTML = `<section class="payoutPage">
      <button class="payoutBack" type="button" onclick="go(5)">‹ Мои поездки</button>
      <h1>Калькулятор выплаты</h1>
      <section class="payoutPanel" aria-labelledby="payoutHeading">
        <div class="payoutPanelHead">
          <div>
            <p class="payoutEyebrow">Предварительный результат</p>
            <h2 id="payoutHeading">${esc(productName)}</h2>
          </div>
          <span class="payoutBadge">${premium == null ? 'Цена не подтверждена' : `Учебная карточка · ${premiumLabel}`}</span>
        </div>
        <p class="payoutEvent">Событие: ${esc(eventName)}</p>
        <form id="payoutCalcForm" class="payoutForm" novalidate>
          <fieldset class="payoutDelay">
            <legend>Задержка вылета</legend>
            <label>Часы<input id="payoutHours" type="number" inputmode="numeric" min="0" max="72" step="1" value="${draft.delayMinutes == null ? '' : Math.floor(draft.delayMinutes / 60)}"></label>
            <span class="payoutTimeSep">:</span>
            <label>Минуты<input id="payoutMinutes" type="number" inputmode="numeric" min="0" max="59" step="1" value="${draft.delayMinutes == null ? '' : draft.delayMinutes % 60}"></label>
          </fieldset>
          <label class="payoutProof"><input id="mvp-carrier-proof" type="checkbox" ${draft.carrierProof ? 'checked' : ''}><span>Есть подтверждение задержки от перевозчика</span></label>
          <button id="payoutCalcSubmit" class="payoutCalculate" type="submit">Рассчитать</button>
        </form>
        <div class="payoutExamples" aria-label="Примеры задержки">
          <span>Примеры:</span>
          <button type="button" data-minutes="239">3 ч 59 мин</button>
          <button type="button" data-minutes="240">4 ч 00 мин</button>
          <button type="button" data-minutes="360">6 ч 00 мин</button>
        </div>
        <div id="payoutCalcResult" aria-live="polite"></div>
        <details class="payoutTerms">
          <summary>Как считается сумма</summary>
          <div class="payoutTermsBody">
            <div><span>Порог задержки</span><strong>${threshold}</strong></div>
            <div><span>Учебная формула</span><strong>${formula}</strong></div>
            <div><span>Предел модели</span><strong>${limit}</strong></div>
            <div class="payoutPremium">Цена карточки: ${premiumLabel}</div>
          </div>
        </details>
        <p class="payoutDisclaimer">Сумму считает программа по учебной формуле. Подтверждение и документы для реальной выплаты здесь не проверяются; решение принимает страховщик.</p>
      </section>
    </section>`;

    if (currentResult) showPayoutResult(currentResult);
    else showPayoutIdle();
  }

  function requestMatchesDraft() {
    return Boolean(
      mvpClaimPreview && mvpClaimPreviewRequest &&
      Number(mvpClaimPreviewRequest.delay_minutes) === draft?.delayMinutes &&
      Boolean(mvpClaimPreviewRequest.carrier_proof) === draft?.carrierProof &&
      (mvpClaimPreviewRequest.event_type || 'delay') === eventType
    );
  }

  function setupCalculatorForm() {
    const form = document.getElementById('payoutCalcForm');
    if (!form || form.dataset.bound === 'true') return;
    form.dataset.bound = 'true';
    form.addEventListener('input', () => {
      updateDraftFromForm();
      hasCalculated = false;
      showPayoutIdle('Изменения пока не рассчитаны. Нажмите «Рассчитать».');
    });
    form.addEventListener('change', () => {
      updateDraftFromForm();
      hasCalculated = false;
      showPayoutIdle('Изменения пока не рассчитаны. Нажмите «Рассчитать».');
    });
    form.addEventListener('submit', event => {
      event.preventDefault();
      updateDraftFromForm();
      hasCalculated = true;
      requestMvpClaimPreview();
    });
    document.querySelectorAll('.payoutExamples button').forEach(button => {
      button.addEventListener('click', () => {
        const total = Number(button.dataset.minutes);
        draft = {...draft, delayMinutes: total};
        document.getElementById('payoutHours').value = Math.floor(total / 60);
        document.getElementById('payoutMinutes').value = total % 60;
        form.requestSubmit();
      });
    });
  }

  function updateDraftFromForm() {
    const hoursValue = document.getElementById('payoutHours')?.value ?? '';
    const minutesValue = document.getElementById('payoutMinutes')?.value ?? '';
    const total = (Number(hoursValue) || 0) * 60 + (Number(minutesValue) || 0);
    draft = {
      delayMinutes: total,
      carrierProof: Boolean(document.getElementById('mvp-carrier-proof')?.checked)
    };
    hours = total / 60;
  }

  setupMvpClaimPreview = function () {
    if (page === 14) setupCalculatorForm();
  };

  requestMvpClaimPreview = async function () {
    if (page !== 14) return;
    if (!mvpPolicy?.policy_id) {
      showPayoutError('Не найден учебный полис. Откройте поездку с оформленной карточкой.');
      return;
    }
    const hoursInput = document.getElementById('payoutHours');
    const minutesInput = document.getElementById('payoutMinutes');
    const hoursValue = Number(hoursInput?.value || 0);
    const minutesValue = Number(minutesInput?.value || 0);
    if (!hoursInput?.value.trim() && !minutesInput?.value.trim()) {
      showPayoutError('Укажите длительность задержки.');
      hasCalculated = false;
      return;
    }
    if (!Number.isInteger(hoursValue) || hoursValue < 0 || hoursValue > 72 || !Number.isInteger(minutesValue) || minutesValue < 0 || minutesValue > 59 || hoursValue === 72 && minutesValue > 0) {
      showPayoutError('Введите целые часы от 0 до 72 и минуты от 0 до 59.');
      return;
    }

    updateDraftFromForm();
    const requestId = ++mvpClaimRequestId;
    const values = {
      event_type: eventType === 'cancel' || eventType === 'baggage' ? eventType : 'delay',
      delay_hours: draft.delayMinutes / 60,
      delay_minutes: draft.delayMinutes,
      expenses_rub: 0,
      carrier_confirmed: draft.carrierProof,
      carrier_proof: draft.carrierProof,
      mode: 'DEMO'
    };
    mvpClaimPreview = null;
    mvpClaimPreviewRequest = null;
    mvpClaimSubmissionId = null;
    const button = document.getElementById('payoutCalcSubmit');
    if (button) {
      button.disabled = true;
      button.textContent = 'Считаем…';
    }
    showPayoutIdle('Считаем по условиям карточки…');
    try {
      const result = await flightApi('/policies/' + encodeURIComponent(mvpPolicy.policy_id) + '/claim-preview', {
        method: 'POST',
        body: JSON.stringify(values)
      });
      if (requestId !== mvpClaimRequestId || page !== 14) return;
      mvpClaimPreview = result;
      mvpClaimPreviewRequest = values;
      window.mvpClaimAmount = result.amount_rub ?? 0;
      showPayoutResult(result);
    } catch (error) {
      if (requestId === mvpClaimRequestId && page === 14) showPayoutError(error.message || 'Не удалось выполнить расчёт.');
    } finally {
      if (requestId === mvpClaimRequestId && page === 14 && button) {
        button.disabled = false;
        button.textContent = 'Рассчитать';
      }
    }
  };

  function showPayoutIdle(message = 'Введите задержку, отметьте подтверждение перевозчика и нажмите «Рассчитать».') {
    const result = document.getElementById('payoutCalcResult');
    if (!result) return;
    result.innerHTML = '';
    const note = document.createElement('p');
    note.className = 'payoutIdle';
    note.textContent = message;
    result.append(note);
  }

  function showPayoutError(message) {
    const result = document.getElementById('payoutCalcResult');
    if (!result) return;
    result.innerHTML = '';
    const notice = document.createElement('div');
    notice.className = 'payoutOutcome payoutOutcomeError';
    notice.textContent = message;
    result.append(notice);
  }

  function showPayoutResult(result) {
    const host = document.getElementById('payoutCalcResult');
    if (!host) return;
    const states = {
      APPROVE_CONDITIONAL: ['Расчёт по учебной формуле', 'payoutOutcomeSuccess'],
      ELIGIBLE: ['Расчёт по учебной формуле', 'payoutOutcomeSuccess'],
      NEED_INFO: ['Нужно подтверждение', 'payoutOutcomeWait'],
      DENY: ['Порог учебной модели не достигнут', 'payoutOutcomeNo'],
      MANUAL_REVIEW: ['Нужна ручная проверка', 'payoutOutcomeWait']
    };
    const [title, tone] = states[result.status] || ['Результат расчёта', 'payoutOutcomeWait'];
    host.innerHTML = '';
    const card = document.createElement('article');
    card.className = `payoutOutcome ${tone}`;
    const heading = document.createElement('h3');
    heading.textContent = title;
    card.append(heading);
    const amount = document.createElement('p');
    amount.className = 'payoutAmount';
    amount.textContent = ['APPROVE_CONDITIONAL', 'ELIGIBLE'].includes(result.status) && result.amount_rub != null
      ? `${new Intl.NumberFormat('ru-RU', {maximumFractionDigits: 0}).format(result.amount_rub)} ₽`
      : '—';
    card.append(amount);
    const explanation = document.createElement('p');
    explanation.className = 'payoutExplanation';
    explanation.textContent = result.explanation || 'Расчёт завершён.';
    card.append(explanation);
    if (result.missing_labels?.length) {
      const missing = document.createElement('p');
      missing.className = 'payoutMissing';
      missing.textContent = `Нужно предоставить: ${result.missing_labels.join(', ')}.`;
      card.append(missing);
    }
    if (result.steps?.length) {
      const list = document.createElement('ol');
      list.className = 'payoutSteps';
      for (const step of result.steps) {
        const item = document.createElement('li');
        item.textContent = step;
        list.append(item);
      }
      card.append(list);
    }
    if (result.limit != null) {
      const limit = document.createElement('small');
      limit.className = 'payoutLimit';
      limit.textContent = `Предел учебной модели: ${new Intl.NumberFormat('ru-RU', {maximumFractionDigits: 0}).format(result.limit)} ₽`;
      card.append(limit);
    }
    if (result.basis?.length) {
      const basis = document.createElement('small');
      basis.className = 'payoutBasis';
      basis.textContent = `Основание: ${result.basis.join('; ')}`;
      card.append(basis);
    }
    if (result.limitation) {
      const limitation = document.createElement('small');
      limitation.className = 'payoutLimitation';
      limitation.textContent = result.limitation;
      card.append(limitation);
    }
    host.append(card);
  }
})();
