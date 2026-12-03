/* Расчёт решения по обращению в браузере. Те же правила, что в claims/engine.py:
   числа берутся из terms/demo_models.json. Нужен для режима без сервера. */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.ClaimsEngine = api;
})(typeof self !== 'undefined' ? self : this, function () {
  const APPROVE = 'APPROVE_CONDITIONAL';
  const DENY = 'DENY';
  const NEED_INFO = 'NEED_INFO';
  const MANUAL_REVIEW = 'MANUAL_REVIEW';

  const money = value => Math.round(value * 100) / 100;

  function result(modelId, model, decision, reason, basis, steps, extra) {
    return Object.assign({
      policy_id: modelId,
      model_version: model.version,
      decision,
      amount: null,
      currency: null,
      reason,
      basis: basis.filter(Boolean),
      missing: [],
      steps,
      limitation: model.limitation
    }, extra || {});
  }

  const deny = (modelId, model, reason, basis, steps) =>
    result(modelId, model, DENY, reason, [basis], steps, { amount: 0, currency: 'RUB' });

  function hourly(modelId, model, delay) {
    const threshold = model.threshold_minutes;
    if (delay <= threshold) {
      return deny(modelId, model, 'DELAY_BELOW_THRESHOLD', model.basis.threshold,
        [`Задержка ${delay} мин не превышает порог ${threshold} мин.`]);
    }
    const hours = Math.floor(delay / 60);
    const paid = Math.min(model.max_paid_hours, hours - model.free_hours);
    const raw = model.rate * paid;
    const amount = Math.min(raw, model.cap);
    const steps = [
      `Задержка ${delay} мин больше порога ${threshold} мин.`,
      `Полных часов ${hours}, оплачиваемых min(${model.max_paid_hours}; ${hours} − ${model.free_hours}) = ${paid}.`,
      `${paid} × ${model.rate} = ${raw} ${model.currency}.`
    ];
    if (raw > amount) steps.push(`Сумма ограничена лимитом ${model.cap} ${model.currency}.`);
    return result(modelId, model, APPROVE, 'DELAY_ABOVE_THRESHOLD', [model.basis.amount], steps,
      { amount: money(amount), currency: model.currency });
  }

  function fixed(modelId, model, delay) {
    if (delay <= model.deny_up_to_minutes) {
      return deny(modelId, model, 'DELAY_BELOW_THRESHOLD', model.basis.threshold,
        [`Задержка ${delay} мин не превышает ${model.deny_up_to_minutes} мин.`]);
    }
    if (delay <= model.manual_review_up_to_minutes) {
      return result(modelId, model, MANUAL_REVIEW, 'BORDERLINE_DELAY', [model.basis.threshold],
        [`Задержка ${delay} мин попадает в диапазон ${model.deny_up_to_minutes + 1}–${model.manual_review_up_to_minutes} мин, который в таблице не утверждён.`]);
    }
    return result(modelId, model, APPROVE, 'DELAY_ABOVE_THRESHOLD', [model.basis.amount], [
      `Задержка ${delay} мин не меньше ${model.manual_review_up_to_minutes + 1} мин.`,
      `Фиксированная компенсация ${model.amount} ${model.currency} (расчётный эквивалент, без конвертации).`
    ], { amount: money(model.amount), currency: model.currency });
  }

  function expenseBased(modelId, model, delay, inputs) {
    const threshold = model.threshold_minutes;
    if (delay <= threshold) {
      return deny(modelId, model, 'DELAY_BELOW_THRESHOLD', model.basis.threshold,
        [`Задержка ${delay} мин не превышает порог ${threshold} мин.`]);
    }
    const hours = Math.floor(delay / 60);
    const expenses = inputs.expenses_by_hour || {};
    const partial = inputs.partial_hour_expenses === true || Object.keys(expenses).some(h => Number(h) > hours);
    if (partial) {
      return result(modelId, model, MANUAL_REVIEW, 'PARTIAL_HOUR', [model.basis.threshold],
        ['Есть расходы за неполный час. Как считать такой час, в таблице не определено.']);
    }
    if (inputs.receipts_present !== true || Object.keys(expenses).length === 0) {
      const missing = inputs.receipts_present !== true ? ['receipts_present'] : ['expenses_by_hour'];
      return result(modelId, model, NEED_INFO, 'MISSING_EXPENSES', [model.basis.documents],
        ['Нужны оригиналы оплаченных счетов и суммы расходов по часам.'], { missing });
    }
    let total = 0;
    const steps = [`Задержка ${delay} мин больше порога ${threshold} мин, оплачиваются часы с ${model.first_paid_hour}-го.`];
    for (let hour = model.first_paid_hour; hour <= hours; hour += 1) {
      const spent = Number(expenses[String(hour)] || 0);
      const counted = Math.min(spent, model.hourly_cap);
      total += counted;
      steps.push(`Час ${hour}: расходы ${spent}, принято min(${spent}; ${model.hourly_cap}) = ${counted}.`);
    }
    const amount = Math.min(total, model.cap);
    steps.push(`Итого ${total} ${model.currency}.`);
    if (total > amount) steps.push(`Сумма ограничена лимитом ${model.cap} ${model.currency}.`);
    return result(modelId, model, APPROVE, 'DELAY_ABOVE_THRESHOLD', [model.basis.amount], steps,
      { amount: money(amount), currency: model.currency });
  }

  function liveGuard(modelId, model, inputs) {
    const reasons = [];
    if (inputs.version_confirmed !== true) reasons.push('не подтверждена редакция правил');
    if (inputs.territory_eligible == null) reasons.push('не подтверждено условие: территория');
    if (inputs.period_eligible == null) reasons.push('не подтверждено условие: срок');
    if (inputs.currency_conflict) reasons.push('конфликт валюты договора');
    if (inputs.receipts_present === false) reasons.push('нет чеков');
    if (inputs.home_airport) reasons.push('событие в аэропорту постоянного места жительства');
    if (inputs.event_started_before_expiry || inputs.departure_after_expiry) reasons.push('событие рядом с окончанием срока полиса');
    if (inputs.alternative_offered_within_4h) reasons.push('перевозчик предложил альтернативу');
    const steps = ['Коммерческий тариф не допущен к автоматическому решению.']
      .concat(reasons.map(r => r.charAt(0).toUpperCase() + r.slice(1) + '.'));
    return result(modelId, model, MANUAL_REVIEW, 'LIVE_GUARD', Object.values(model.basis), steps);
  }

  function evaluateClaim(policyId, inputs, models) {
    const model = models[policyId];
    if (!model) throw new Error(`Неизвестная модель полиса: ${policyId}`);

    for (const rule of model.exclusions) {
      if (inputs[rule.field] === rule.equals) return deny(policyId, model, rule.reason, rule.basis, [rule.text]);
    }
    if (model.mode === 'LIVE_GUARD') return liveGuard(policyId, model, inputs);

    const missing = [];
    if (inputs.delay_minutes == null) missing.push('delay_minutes');
    if (inputs.carrier_confirmation !== true) missing.push('carrier_confirmation');
    if (missing.length) {
      const steps = [];
      if (missing.includes('delay_minutes')) steps.push('Не указаны первоначальное и фактическое время вылета.');
      if (missing.includes('carrier_confirmation')) steps.push('Нет подтверждения задержки от перевозчика.');
      return result(policyId, model, NEED_INFO, 'MISSING_DOCUMENTS', [model.basis.documents], steps, { missing });
    }

    const delay = Math.trunc(inputs.delay_minutes);
    if (model.kind === 'HOURLY') return hourly(policyId, model, delay);
    if (model.kind === 'FIXED') return fixed(policyId, model, delay);
    if (model.kind === 'EXPENSE_BASED') return expenseBased(policyId, model, delay, inputs);
    throw new Error(`Неизвестный тип выплаты: ${model.kind}`);
  }

  const DEFAULT_INPUTS = {
    policy_active: true, cause_covered: true, document_fraud_confirmed: false, passenger_late: false,
    arrival_only: false, registered: true, voluntary_refusal: false, aggregate_sufficient: true
  };

  const buildInputs = (delayMinutes, carrierConfirmation) =>
    Object.assign({}, DEFAULT_INPUTS, { delay_minutes: delayMinutes, carrier_confirmation: Boolean(carrierConfirmation) });

  return { evaluateClaim, buildInputs, APPROVE, DENY, NEED_INFO, MANUAL_REVIEW };
});
