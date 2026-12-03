const policyList = document.querySelector('#policy-list');
const emptyState = document.querySelector('#policies-empty');

function readPolicies() {
  try {
    const records = JSON.parse(localStorage.getItem('demo-issued-policies') || '[]');
    if (Array.isArray(records) && records.length) return records;
  } catch {
    try {
      const records = JSON.parse(sessionStorage.getItem('demo-issued-policies') || '[]');
      return Array.isArray(records) ? records : [];
    } catch {
      return [];
    }
  }
  try {
    const records = JSON.parse(sessionStorage.getItem('demo-issued-policies') || '[]');
    return Array.isArray(records) ? records : [];
  } catch {
    return [];
  }
}

function dateLabel(value) {
  if (!value) return 'Не указана';
  const date = /^\d{4}-\d{2}-\d{2}$/.test(value) ? new Date(`${value}T12:00:00`) : new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'long', year: 'numeric' }).format(date);
}

function field(label, value) {
  const item = document.createElement('div');
  item.className = 'policy-record-field';
  const name = document.createElement('span');
  name.textContent = label;
  const text = document.createElement('strong');
  text.textContent = value || 'Не указано';
  item.append(name, text);
  return item;
}

function createPolicyCard(policy) {
  const card = document.createElement('article');
  card.className = 'policy-record';

  const heading = document.createElement('div');
  heading.className = 'policy-record-heading';
  const routeBlock = document.createElement('div');
  const eyebrow = document.createElement('p');
  eyebrow.className = 'eyebrow';
  eyebrow.textContent = 'Учебный полис';
  const route = document.createElement('h2');
  route.textContent = `${policy.origin || 'Город не указан'} — ${policy.destination || 'город не указан'}`;
  routeBlock.append(eyebrow, route);
  const badge = document.createElement('span');
  badge.className = 'policy-record-badge';
  badge.textContent = 'Оформлен';
  heading.append(routeBlock, badge);

  const number = document.createElement('p');
  number.className = 'policy-record-number';
  number.textContent = `Полис № ${policy.policy_id || 'не указан'}`;

  const details = document.createElement('div');
  details.className = 'policy-record-grid';
  details.append(
    field('Дата поездки', dateLabel(policy.departure_date)),
    field('Пассажиры', policy.passenger_count ? `${policy.passenger_count} ${policy.passenger_count === 1 ? 'пассажир' : policy.passenger_count < 5 ? 'пассажира' : 'пассажиров'}` : 'Не указано'),
    field('Рейс', policy.flight_id),
    field('Дата оформления', dateLabel(policy.issued_at || policy.created_at)),
    field('Прогноз', policy.risk_label),
    field('Покрытие', 'Задержка авиарейса'),
    field('Версия условий', policy.policy_version)
  );

  card.append(heading, number, details);
  if (policy.forecast_signal) {
    const signal = document.createElement('p');
    signal.className = 'policy-record-signal';
    signal.textContent = policy.forecast_signal;
    card.append(signal);
  }
  return card;
}

const policies = readPolicies().sort((first, second) => new Date(second.issued_at || second.created_at || 0) - new Date(first.issued_at || first.created_at || 0));

if (policies.length) {
  for (const policy of policies) policyList.append(createPolicyCard(policy));
} else {
  emptyState.hidden = false;
}
