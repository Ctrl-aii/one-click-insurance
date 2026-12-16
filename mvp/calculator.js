(() => {
  const previousRender = render;
  let draft = null;
  let hasCalculated = false;
  let contextKey = '';

  window.resetPayoutCalculator = function () {
    draft = null;
    hasCalculated = false;
    contextKey = '';
    mvpClaimRequestId++;
    mvpClaimPreview = null;
    mvpClaimPreviewRequest = null;
    mvpClaimSubmissionId = null;
    window.mvpClaimPolicyId = null;
    window.mvpClaimAmount = 0;
  };

  render = function () {
    previousRender();
    if (page !== 14) return;
    const overlays = [...app.querySelectorAll(':scope > .overlay')];
    renderCalculatorPage();
    app.insertAdjacentHTML('beforeend', widget());
    overlays.forEach(overlay => app.append(overlay));
    setupMvpClaimPreview();
  };

  function initialDraft() {
    return {
      delayMinutes: null,
      carrierProof: false,
      territoryOk: null,
      previousPayoutPaid: null
    };
  }

  function renderCalculatorPage() {
    const key = `${flightState.tripId}:${mvpPolicy?.policy_id}:${eventType}`;
    if (contextKey !== key) {
      window.resetPayoutCalculator();
      contextKey = key;
    }
    draft ||= initialDraft();
    const activePlan = mvpPolicy?.product_id || mvpPolicy?.plan_id || plan;
    const productNames = {'ALFA-SR': 'АльфаТревел Классик C', 'EVRO-SR': 'Евроинс Туристическое Страхование', basic: 'Базовая учебная модель', extended: 'Расширенная учебная модель'};
    const productPrices = {'ALFA-SR': 133.30, 'EVRO-SR': 428.66, basic: 390, extended: 790};
    const productName = mvpPolicy?.product?.name || productNames[activePlan] || planName();
    const premium = Number(mvpPolicy?.price_rub) || productPrices[activePlan] || price();
    const premiumLabel = `Цена в демо · ${new Intl.NumberFormat('ru-RU', {minimumFractionDigits: 2, maximumFractionDigits: 2}).format(premium)} ₽`;
    const eventNames = {delay: 'задержка рейса', cancel: 'отмена рейса', baggage: 'багаж'};
    const eventName = eventNames[eventType] || eventNames.delay;
    const currentResult = hasCalculated && requestMatchesDraft() ? mvpClaimPreview : null;
    const productId = activePlan;
    const isAlfa = productId === 'ALFA-SR';
    const isEvro = productId === 'EVRO-SR';
    const threshold = isAlfa ? 'Строго больше 240 минут' : 'От 240 минут включительно';
    const formula = isAlfa
      ? '1 250 ₽ за каждый полный час начиная с четвёртого'
      : isEvro
        ? 'Фиксированная выплата 50 € при выполнении условий'
        : '1 000 ₽ за каждый полный час, максимум 10 000 ₽';
    const limit = isAlfa ? '15 000 ₽' : isEvro ? '50 €' : '10 000 ₽';

    app.innerHTML = `<section class="payoutPage">
      <button class="payoutBack" type="button" onclick="go(5)">‹ Мои поездки</button>
      <h1>Калькулятор выплаты</h1>
      <section class="payoutPanel" aria-labelledby="payoutHeading">
        <div class="payoutPanelHead">
          <div>
            <p class="payoutEyebrow">Предварительный результат</p>
            <h2 id="payoutHeading">${esc(productName)}</h2>
          </div>
          <span class="payoutBadge">${premiumLabel}</span>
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
          ${isEvro ? `<label class="payoutCondition">Территория в полисе подходит<select id="mvp-territory-ok"><option value="" ${draft.territoryOk == null ? 'selected' : ''}>Не проверено</option><option value="true" ${draft.territoryOk === true ? 'selected' : ''}>Да</option><option value="false" ${draft.territoryOk === false ? 'selected' : ''}>Нет</option></select></label><label class="payoutCondition">По общему лимиту уже была выплата?<select id="mvp-previous-payout"><option value="" ${draft.previousPayoutPaid == null ? 'selected' : ''}>Не знаю</option><option value="false" ${draft.previousPayoutPaid === false ? 'selected' : ''}>Нет</option><option value="true" ${draft.previousPayoutPaid === true ? 'selected' : ''}>Да</option></select></label>` : ''}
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
            <div class="payoutPremium">${premiumLabel}</div>
            ${isEvro ? '<p>Валюта договора не подтверждена. Применимость зависит от территории, указанной в полисе.</p>' : ''}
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
      mvpClaimPreview && mvpClaimPreviewRequest && window.mvpClaimPolicyId === mvpPolicy?.policy_id &&
      Number(mvpClaimPreviewRequest.delay_minutes) === draft?.delayMinutes &&
      Boolean(mvpClaimPreviewRequest.carrier_proof) === draft?.carrierProof &&
      (mvpClaimPreviewRequest.territory_ok ?? null) === (draft?.territoryOk ?? null) &&
      (mvpClaimPreviewRequest.previous_payout_paid ?? null) === (draft?.previousPayoutPaid ?? null) &&
      (mvpClaimPreviewRequest.event_type || 'delay') === eventType
    );
  }

  function setupCalculatorForm() {
    const form = document.getElementById('payoutCalcForm');
    if (!form || form.dataset.bound === 'true') return;
    form.dataset.bound = 'true';
    form.addEventListener('input', () => {
      invalidateCalculation();
      updateDraftFromForm();
      hasCalculated = false;
      showPayoutIdle('Изменения пока не рассчитаны. Нажмите «Рассчитать».');
    });
    form.addEventListener('change', () => {
      invalidateCalculation();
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

  function invalidateCalculation() {
    mvpClaimRequestId++;
    mvpClaimPreview = null;
    mvpClaimPreviewRequest = null;
    window.mvpClaimPolicyId = null;
    const button = document.getElementById('payoutCalcSubmit');
    if (button) {
      button.disabled = false;
      button.textContent = 'Рассчитать';
    }
  }

  function updateDraftFromForm() {
    const hoursValue = document.getElementById('payoutHours')?.value ?? '';
    const minutesValue = document.getElementById('payoutMinutes')?.value ?? '';
    const total = (Number(hoursValue) || 0) * 60 + (Number(minutesValue) || 0);
    draft = {
      delayMinutes: total,
      carrierProof: Boolean(document.getElementById('mvp-carrier-proof')?.checked),
      territoryOk: document.getElementById('mvp-territory-ok')?.value === 'true' ? true : document.getElementById('mvp-territory-ok')?.value === 'false' ? false : null,
      previousPayoutPaid: document.getElementById('mvp-previous-payout')?.value === 'true' ? true : document.getElementById('mvp-previous-payout')?.value === 'false' ? false : null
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
    const policyId = mvpPolicy.policy_id;
    const form = document.getElementById('payoutCalcForm');
    const values = {
      event_type: eventType === 'cancel' || eventType === 'baggage' ? eventType : 'delay',
      delay_hours: draft.delayMinutes / 60,
      delay_minutes: draft.delayMinutes,
      expenses_rub: 0,
      carrier_confirmed: draft.carrierProof,
      carrier_proof: draft.carrierProof,
      risk_included: true,
      period_ok: true,
      territory_ok: draft.territoryOk,
      previous_payout_paid: draft.previousPayoutPaid,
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
      if (requestId !== mvpClaimRequestId || page !== 14 || policyId !== mvpPolicy?.policy_id || form !== document.getElementById('payoutCalcForm')) return;
      mvpClaimPreview = result;
      mvpClaimPreviewRequest = values;
      window.mvpClaimPolicyId = policyId;
    window.mvpClaimAmount = result.amount ?? result.amount_rub ?? 0;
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
      DENY: [result.assessment?.limit_exhausted ? 'Общий лимит уже использован' : result.assessment?.threshold_not_met ? 'Порог учебной модели не достигнут' : 'Условия выплаты не выполнены', 'payoutOutcomeNo'],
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
    const award = ['APPROVE_CONDITIONAL', 'ELIGIBLE'].includes(result.status);
    const thresholdZero = result.assessment?.threshold_not_met === true;
    const exhaustedLimit = result.assessment?.limit_exhausted === true;
    const value = award ? result.amount : thresholdZero || exhaustedLimit ? result.amount : null;
    const currency = result.currency || result.limit_currency;
    const symbol = currency === 'EUR' ? '€' : currency === 'RUB' ? '₽' : '';
    amount.textContent = value == null || !symbol
      ? '—'
      : `${new Intl.NumberFormat('ru-RU', {maximumFractionDigits: 2}).format(value)} ${symbol}`;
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
      const limitSymbol = result.limit_currency === 'EUR' ? '€' : '₽';
      limit.textContent = `Общий учебный лимит: ${new Intl.NumberFormat('ru-RU', {maximumFractionDigits: 2}).format(result.limit)} ${limitSymbol}`;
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
