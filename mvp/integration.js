const flightState = {
  places: {from: null, to: null},
  flights: [],
  connections: [],
  selected: null,
  tripId: null,
  user: null,
  authOpen: false,
  afterAuth: null,
  status: '',
  weather: null
};

const checkoutDraft = {email: 'example@demo.ru', phone: '+7 900 000 00 00', personalConsent: false, termsConsent: false};
const pageHistory = [];
let searchOriginPage = 0;

function saveCheckoutDraft() {
  const email = document.getElementById('checkoutEmail');
  const phone = document.getElementById('checkoutPhone');
  const personalConsent = document.getElementById('c1');
  const termsConsent = document.getElementById('c2');
  if (email) checkoutDraft.email = email.value;
  if (phone) checkoutDraft.phone = phone.value;
  if (personalConsent) checkoutDraft.personalConsent = personalConsent.checked;
  if (termsConsent) checkoutDraft.termsConsent = termsConsent.checked;
}

function continueWithoutInsurance() {
  insured = false;
  go(3);
}

async function flightApi(path, options = {}) {
  const response = await fetch('/api/v2' + path, {
    credentials: 'same-origin',
    headers: {'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest'},
    ...options
  });
  const result = await response.json();
  if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : 'Сервер не ответил.');
  return result;
}

function flightDate() {
  const match = /^(\d{1,2}) (декабря|января|февраля)$/.exec(date);
  if (!match) return null;
  const month = {декабря: '12', января: '01', февраля: '02'}[match[2]];
  return `${month === '12' ? '2026' : '2027'}-${month}-${match[1].padStart(2, '0')}`;
}

const placeTimers = {from: null, to: null};
const placeRequests = {from: 0, to: 0};
suggest = function (input, kind) {
  flightState.places[kind] = null;
  flightState.selected = null;
  const request = ++placeRequests[kind];
  clearTimeout(placeTimers[kind]);
  const box = document.getElementById(kind + 'List');
  box.replaceChildren();
  const query = input.value.trim();
  if (query.length < 2) return;
  placeTimers[kind] = setTimeout(async () => {
    try {
      const data = await flightApi('/places?q=' + encodeURIComponent(query));
      if (request !== placeRequests[kind] || input.value.trim() !== query) return;
      for (const place of data.places) {
        const button = document.createElement('button');
        button.className = 'alt';
        button.type = 'button';
        button.textContent = place.name + (place.region ? ' · ' + place.region : '');
        button.onclick = () => {
          flightState.places[kind] = place;
          if (kind === 'from') from = place.name;
          else to = place.name;
          render();
        };
        box.append(button);
      }
      if (!data.places.length) box.textContent = 'Город не найден';
    } catch (error) {
      box.textContent = error.message;
    }
  }, 240);
};

const originalTripPolicyOptions = tripPolicyOptions;
tripPolicyOptions = function () {
  return originalTripPolicyOptions() + ([1, 3].includes(page) ? '<button class="insuranceSkip" type="button" onclick="continueWithoutInsurance()">Продолжить без страховки</button>' : '');
};

search = async function () {
  if (cat !== 0) {
    flightState.status = 'Поиск через Яндекс Расписания пока работает для авиарейсов.';
    render();
    return;
  }
  if (!flightState.places.from || !flightState.places.to) {
    flightState.status = 'Выберите оба города из подсказок.';
    render();
    return;
  }
  const departureDate = flightDate();
  if (!departureDate) {
    showModal('date');
    return;
  }
  const animationStartedAt = Date.now();
  const finishLoadingAnimation = async () => {
    const remaining = 2000 - (Date.now() - animationStartedAt);
    if (remaining > 0) await new Promise(resolve => setTimeout(resolve, remaining));
  };
  flightState.status = 'Ищем рейсы…';
  go(12);
  try {
    const query = new URLSearchParams({
      origin_id: flightState.places.from.id,
      destination_id: flightState.places.to.id,
      departure_date: departureDate
    });
    const data = await flightApi('/flights?' + query);
    flightState.flights = data.flights;
    flightState.connections = data.connections || [];
    flightState.status = data.status !== 'LIVE' ? data.message : data.flights.length ? '' : flightState.connections.length ? 'Прямых рейсов нет. Найдены варианты с пересадкой.' : 'Рейсы на эту дату не найдены.';
    await finishLoadingAnimation();
    if (page === 12) go(10);
  } catch (error) {
    flightState.flights = [];
    flightState.connections = [];
    flightState.status = error.message;
    await finishLoadingAnimation();
    if (page === 12) go(10);
  }
};

calendar = function () {
  return ['Декабрь', 'Январь', 'Февраль'].map((month, index) => {
    const year = index === 0 ? 2026 : 2027;
    const count = index === 1 ? 31 : index === 2 ? 28 : 31;
    const offset = [1, 4, 0][index];
    const monthName = ['декабря', 'января', 'февраля'][index];
    return `<section><h2>${month} <small>${year}</small></h2><div class="days">${Array.from({length: offset}, () => '<span></span>').join('')}${Array.from({length: count}, (_, day) => {
      const value = `${year}-${String(index === 0 ? 12 : index).padStart(2, '0')}-${String(day + 1).padStart(2, '0')}`;
      return `<button class="${date === `${day + 1} ${monthName}` ? 'chosen' : ''}" ${value < new Date().toISOString().slice(0, 10) ? 'disabled' : ''} onclick="date='${day + 1} ${monthName}';render()">${day + 1}</button>`;
    }).join('')}</div></section>`;
  }).join('');
};

loading = function () {
  return `<section class="sky" style="background-image:url(${pics.sky})">${esc(from)} → ${esc(to)}<br><small>${esc(date)} · ${counts.reduce((sum, count) => sum + count, 0)} пасс · ${esc(cls.toLowerCase())}</small></section><div class="loading"><svg viewBox="0 0 400 100" role="img" aria-label="Самолёт летит по дуге"><path d="M0 95 Q200 -5 400 95" fill="none" stroke="#d5dce5" stroke-width="3"/><path class="progress" d="M0 95 Q200 -5 400 95" fill="none" stroke="#38c96a" stroke-width="3"/><text fill="#38c96a" font-size="22">✈<animateMotion dur="2s" repeatCount="1" fill="freeze" path="M0 95 Q200 -5 400 95"/></text></svg><h2>Ищем рейсы</h2><p>${esc(from)} → ${esc(to)}</p></div>`;
};

function scheduleCard(flight, index) {
  const departure = flight.departure.replace('T', ' ').slice(0, 16);
  const arrival = flight.arrival ? flight.arrival.replace('T', ' ').slice(0, 16) : 'время не указано';
  const price = ticketPriceText(flight.price_estimate_rub);
  return card(`<div class="flightTop"><span class="airline">✈</span><div><strong>${esc(flight.carrier || 'Перевозчик не указан')}</strong><small>Рейс ${esc(flight.number)} · ${esc(cls)}</small></div><span class="direct">Прямой</span></div><div class="flightTimes"><div><b>${esc(departure.slice(11))}</b><small>${esc(flight.origin_airport || from)}</small></div><div class="flightLine"><div class="track"><span>✈</span></div><small>По расписанию</small></div><div><b>${esc(arrival.slice(11))}</b><small>${esc(flight.destination_airport || to)}</small></div></div><div class="flightFooter"><span>${esc(departure.slice(0, 10))}</span><span>Билет: ${price} за пассажира · ориентир</span></div>${btn('Выбрать рейс', `selectScheduleFlight(${index})`, 'black')}`, 'flightCard');
}

function ticketPriceText(amount) {
  if (!Number.isFinite(Number(amount)) || Number(amount) <= 0) return 'цена не получена';
  return new Intl.NumberFormat('ru-RU', {maximumFractionDigits: 0}).format(Number(amount)) + ' ₽';
}

function rubText(amount) {
  const value = Number(amount) || 0;
  return new Intl.NumberFormat('ru-RU', {minimumFractionDigits: Number.isInteger(value) ? 0 : 2, maximumFractionDigits: 2}).format(value) + ' ₽';
}

function connectionCard(connection) {
  const departure = connection.departure ? connection.departure.replace('T', ' ').slice(0, 16) : '';
  const arrival = connection.arrival ? connection.arrival.replace('T', ' ').slice(0, 16) : '';
  const legs = connection.legs.map(leg => `<div>${esc(leg.number)}: ${esc(leg.origin_airport)} ${esc((leg.departure || '').slice(11, 16))} → ${esc(leg.destination_airport)} ${esc((leg.arrival || '').slice(11, 16))}</div>`).join('');
  return card(`<div class="flightTop"><span class="airline">✈</span><div><strong>С пересадкой: ${esc(connection.transfers.join(', ') || 'город не указан')}</strong><small>${esc(connection.legs.map(leg => leg.number).join(' + '))}</small></div><span class="direct">Пересадка</span></div><div class="flightTimes"><div><b>${esc(departure.slice(11))}</b><small>${esc(from)}</small></div><div class="flightLine"><div class="track"><span>✈</span></div><small>Местное время</small></div><div><b>${esc(arrival.slice(11))}</b><small>${esc(to)}</small></div></div><div class="flightFooter"><span>${esc(departure.slice(0, 10))}</span><span>Билет: ${ticketPriceText(connection.price_estimate_rub)} за пассажира · ориентир</span></div><div>${legs}</div><p>Оформление страховки для маршрута с пересадкой пока недоступно.</p>`, 'flightCard');
}

function renderScheduleResults() {
  app.innerHTML = btn('‹ Назад', 'go(0)', 'alt') + `<h1>${esc(from)} — ${esc(to)}</h1>` +
    (flightState.status ? card(`<p>${esc(flightState.status)}</p>`) : '') +
    flightState.flights.map(scheduleCard).join('') +
    flightState.connections.map(connectionCard).join('') +
    '<small>Расписание — от <a href="https://rasp.yandex.ru/" target="_blank" rel="noopener noreferrer">Яндекс.Расписаний</a>. Цены билетов сервис не передаёт: показан расчётный ориентир по расстоянию, не тариф для покупки и не подтверждение наличия мест.</small>' + widget();
}

const originalRoute = route;
function selectedOrigin() {
  return from || flightState.selected?.origin || flightState.selected?.origin_airport || '';
}

function selectedDestination() {
  return to || flightState.selected?.destination || flightState.selected?.destination_airport || '';
}

route = function () {
  const flight = flightState.selected;
  if (!flight) return originalRoute();
  const origin = selectedOrigin();
  const destination = selectedDestination();
  const departure = flight.departure ? flight.departure.replace('T', ' ').slice(0, 16) : flightDate();
  const arrival = flight.arrival ? flight.arrival.replace('T', ' ').slice(0, 16) : '';
  const estimate = Number(flight.price_estimate_rub) || 0;
  const passengers = Number(flight.passenger_count) || counts.reduce((sum, count) => sum + count, 0);
  const flightClass = flight.flight_class || cls;
  const carrierCode = String(flight.number || '').match(/^[A-Z0-9]{1,2}/)?.[0] || '';
  const carrierByCode = {FV: 'Россия', SU: 'Аэрофлот', DP: 'Победа', S7: 'S7 Airlines', U6: 'Уральские авиалинии', N4: 'Nordwind'};
  const carrier = flight.carrier || carrierByCode[carrierCode] || 'Перевозчик не указан';
  const scheduleLabel = flight.flight_source === 'YANDEX_RASP' ? 'Из расписания' : 'Рейс сохранён';
  const fare = estimate
    ? `<div class="ticketEstimate"><b>Билет: ${ticketPriceText(estimate)} за пассажира</b><small>Расчётный ориентир по расстоянию, не цена авиакомпании.</small></div>`
    : '<div class="ticketEstimate"><b>Ориентир цены билета не рассчитан</b></div>';
  return card(`<div class="flightTop"><span class="airline">✈</span><div><strong>${esc(carrier)}</strong><small>Рейс ${esc(flight.number)} · ${esc(flightClass)}</small></div><span class="direct">${scheduleLabel}</span></div><div class="flightDates"><small>${esc(departure.slice(0, 10) || 'Дата не сохранена')}</small><small>${esc(arrival.slice(0, 10) || 'Дата прилёта не сохранена')}</small></div><div class="flightTimes"><div><b>${esc(departure.slice(11) || '—')}</b><small>${esc(flight.origin_airport || 'Аэропорт не указан')}</small><small>${esc(origin)}</small></div><div class="flightLine"><div class="track"><span>✈</span></div><small>Без пересадок</small></div><div><b>${esc(arrival.slice(11) || '—')}</b><small>${esc(flight.destination_airport || 'Аэропорт не указан')}</small><small>${esc(destination)}</small></div></div><div class="flightFooter"><span>♙ ${passengers} пассажир(а)</span><span>▣ ${esc(flightClass)}</span><span>Местное время</span></div>${fare}`, 'flightCard');
};

const originalTripLayout = tripLayout;
tripLayout = function (cart) {
  let html = originalTripLayout(cart).replace(btn('Сравнить варианты', 'go(15)', 'outlineInsurance'), '');
  if (!cart && !insured) html = html.replace(btn('Продолжить без страховки', 'go(3)'), btn('Перейти к оформлению', 'go(3)'));
  if (!flightState.selected) return html;
  const passengerCount = Math.max(1, counts.reduce((sum, count) => sum + count, 0));
  const ticketPerPassenger = Number(flightState.selected.price_estimate_rub) || 0;
  const ticketTotal = ticketPerPassenger * passengerCount;
  const insuranceTotal = insured ? price() : 0;
  const ticketSummary = ticketPerPassenger
    ? `<p>Билет (ориентир): ${ticketPriceText(ticketPerPassenger)} за пассажира</p><p>${passengerCount} пассажир(а): ${ticketPriceText(ticketTotal)}</p><p>Страховка: ${rubText(insuranceTotal)}</p><h2>Ориентировочный итог: ${rubText(ticketTotal + insuranceTotal)}</h2><small>Цена рассчитана по расстоянию. Купить билет здесь нельзя.</small>`
    : '<p>Цена билета не получена.</p>';
  html = html.replace(/<p>Билет: 24 500 ₽<\/p><p>Страховка: [\s\S]*?<\/p><h2>Итого: [\s\S]*?<\/h2>/, ticketSummary);
  return html.replace('Погода в Якутске', `Погода: ${esc(selectedDestination())}`)
    .replaceAll('26 декабря · проверяем прогноз', `${esc(date)} · проверяем прогноз`)
    .replaceAll('${moneyPrice()}', moneyPrice());
};

function arrangeTripGrid() {
  if (![1, 3].includes(page)) return;
  const grid = app.querySelector('.tripGrid');
  const flight = grid?.querySelector('.tripLeft .flightCard');
  const passenger = grid?.querySelector('.tripLeft .passengerCard');
  const insurance = grid?.querySelector('.tripRight .compactInsurance');
  if (!grid || !flight || !passenger || !insurance) return;
  grid.replaceChildren(flight, passenger, insurance);
  grid.classList.add('tripGridBalanced');
}

function renderAuth() {
  app.insertAdjacentHTML('beforeend', `<div class="overlay"><div class="sheet travelSheet"><button class="close" type="button" onclick="closeFlightAuth()">×</button><h2>Вход в СпасибоТревел</h2>${flightState.user ? `<p>Вы вошли как ${esc(flightState.user.login)}.</p>${btn('Мои билеты', 'closeFlightAuth();go(5)', 'black')}${btn('Выйти', 'logoutFlight()', 'alt')}` : `<p>Войдите, чтобы продолжить оформление выбранного рейса.</p><form id="flight-auth-form"><label>Логин<input name="login" autocomplete="username" minlength="3" maxlength="30" required></label><label>Пароль<input name="password" type="password" autocomplete="current-password" minlength="12" required></label><button name="mode" value="login" type="submit" class="black">Войти</button><button name="mode" value="register" type="submit" class="alt">Зарегистрироваться</button></form>`}<p id="flight-auth-status" role="status"></p></div></div>`);
  document.getElementById('flight-auth-form')?.addEventListener('submit', submitFlightAuth);
}

const originalRender = render;
render = function () {
  originalRender();
  arrangeTripGrid();
  if (page === 0 || page === 9) {
    const swap = app.querySelector('.swap');
    if (swap) swap.onclick = () => {
      [from, to] = [to, from];
      [flightState.places.from, flightState.places.to] = [flightState.places.to, flightState.places.from];
      flightState.selected = null;
      render();
    };
  }
  if (page === 10) renderScheduleResults();
  if (page === 11 && flightState.selected) {
    const heading = app.querySelector('h1');
    if (heading) heading.textContent = 'Демо-оформление поездки';
    const contact = app.querySelector('.contact');
    const summary = contact?.nextElementSibling;
    const ticketPrice = Number(flightState.selected.price_estimate_rub) || 0;
    const passengerCount = Math.max(1, Number(flightState.selected.passenger_count) || counts.reduce((sum, count) => sum + count, 0));
    const ticketTotal = ticketPrice * passengerCount;
    const insuranceTotal = insured ? price() : 0;
    if (contact) {
      contact.innerHTML = `<h2>Контактные данные</h2><p>Заполните почту и телефон. Данные нужны только для демонстрации: они не отправляются на сервер и не сохраняются в профиле.</p><label>Почта<input id="checkoutEmail" type="email" name="email" autocomplete="email" required value="${esc(checkoutDraft.email)}" oninput="checkoutDraft.email=this.value"></label><label>Телефон<input id="checkoutPhone" type="tel" name="tel" autocomplete="tel" pattern="[+]?[0-9 ()-]{10,20}" required value="${esc(checkoutDraft.phone)}" oninput="checkoutDraft.phone=this.value"></label>`;
      contact.classList.add('checkoutDemoNote');
    }
    if (summary) {
      summary.classList.add('checkoutSummary');
      summary.innerHTML = `<h2>Сумма поездки · ориентир</h2><div class="checkoutPriceLine"><span>Билет · ${passengerCount} пассажир(а)</span><strong>${ticketPrice ? ticketPriceText(ticketTotal) : 'Не рассчитано'}</strong></div><div class="checkoutPriceLine"><span>Учебная страховка</span><strong>${rubText(insuranceTotal)}</strong></div><div class="checkoutPriceLine checkoutTotal"><span>Итого для демо</span><strong>${ticketPrice ? rubText(ticketTotal + insuranceTotal) : 'Цена билета неизвестна'}</strong></div><label class="consent"><input id="c1" type="checkbox" ${checkoutDraft.personalConsent ? 'checked' : ''} onchange="checkoutDraft.personalConsent=this.checked">Даю согласие на обработку персональных данных (демо)</label><label class="consent"><input id="c2" type="checkbox" ${checkoutDraft.termsConsent ? 'checked' : ''} onchange="checkoutDraft.termsConsent=this.checked">Принимаю условия пользовательского соглашения (демо)</label><button id="demoCheckoutSubmit" class="black" type="button" onclick="completeMvpPurchase()">Сохранить поездку и открыть билет</button><small>Цена билета рассчитана по расстоянию. Это ориентир, не тариф авиакомпании. Демо не бронирует и не оплачивает билет.</small>`;
    }
  }
  if (page === 5 && paid && policy) {
    const productCard = app.querySelector('.ticketInsurance');
    const ticketsGrid = productCard?.closest('.ticketsGrid');
    if (productCard && ticketsGrid && !ticketsGrid.querySelector('.ticketCalculatorCard')) {
      const calculatorCard = document.createElement('section');
      calculatorCard.className = 'ticketCalculatorCard';
      const title = document.createElement('h2');
      title.textContent = 'Калькулятор выплаты';
      const note = document.createElement('p');
      note.className = 'calculatorNote';
      note.textContent = 'Проверьте примерный результат учебной формулы для этой поездки.';
      const button = document.createElement('button');
      button.className = 'ticketCalculatorAction';
      button.type = 'button';
      button.textContent = 'Открыть калькулятор выплаты';
      button.onclick = () => { eventType = 'delay'; calc(); };
      calculatorCard.append(title, note, button);
      ticketsGrid.append(calculatorCard);
    }
  }
  if (page === 4 && paid && policy) {
    const policyCard = app.querySelector('.confirmInsurance');
    if (policyCard && !policyCard.querySelector('.ticketCalculatorAction')) {
      const button = document.createElement('button');
      button.className = 'ticketCalculatorAction';
      button.type = 'button';
      button.textContent = 'Открыть калькулятор выплаты';
      button.onclick = () => { eventType = 'delay'; calc(); };
      policyCard.append(button);
    }
  }
  if (page === 14) {
    const heading = app.querySelector('h1');
    if (heading) heading.textContent = 'Калькулятор учебной выплаты';
  }
  if (page === 5 && paid && flightState.selected) {
    const tickets = app.querySelector('.ticketsGrid');
    if (tickets && !app.querySelector('.ticketSavedNotice')) {
      const heading = document.createElement('h1');
      heading.textContent = 'Сохранённая поездка';
      const notice = document.createElement('p');
      notice.className = 'ticketSavedNotice';
      notice.textContent = 'Это учебная запись: билет не оплачен и не является документом для посадки.';
      tickets.before(heading, notice);
    }
  }
  if (page === 7 && flightState.selected) {
    const claimRoute = [...app.querySelectorAll('p')].find(item => item.textContent.includes('S7 3007 · Полис №'));
    if (claimRoute) claimRoute.textContent = `${flightState.selected.number} · Полис № ${mvpPolicy?.policy_id || '—'}`;
  }
  if (page === 13 && flightState.selected) {
    const policyRoute = [...app.querySelectorAll('p')].find(item => item.textContent.includes('Москва — Якутск · S7 3007'));
    if (policyRoute?.lastChild) policyRoute.lastChild.textContent = `${selectedOrigin()} — ${selectedDestination()} · ${flightState.selected.number}`;
  }
  if (flightState.authOpen) renderAuth();
};

function openFlightAuth(next) {
  flightState.afterAuth = next || null;
  flightState.authOpen = true;
  render();
}

function closeFlightAuth() {
  flightState.authOpen = false;
  flightState.afterAuth = null;
  render();
}

async function submitFlightAuth(event) {
  event.preventDefault();
  const submitter = event.submitter;
  const form = event.currentTarget;
  const status = document.getElementById('flight-auth-status');
  const values = Object.fromEntries(new FormData(form));
  try {
    const user = await flightApi('/auth/' + submitter.value, {method: 'POST', body: JSON.stringify(values)});
    flightState.user = user;
    flightState.authOpen = false;
    const next = flightState.afterAuth;
    flightState.afterAuth = null;
    render();
    if (next) await next();
  } catch (error) {
    status.textContent = error.message;
  }
}

async function logoutFlight() {
  await flightApi('/auth/logout', {method: 'POST'});
  flightState.user = null;
  flightState.tripId = null;
  flightState.selected = null;
  paid = false;
  policy = false;
  mvpPolicy = null;
  closeFlightAuth();
  go(0);
}

async function selectScheduleFlight(index) {
  pageHistory.length = 0;
  flightState.selected = flightState.flights[index];
  flightState.tripId = null;
  flightState.weather = null;
  plan = 'ALFA-SR';
  insured = false;
  paid = false;
  policy = false;
  mvpPolicy = null;
  mvpClaimPreview = null;
  mvpClaimPreviewRequest = null;
  mvpClaimSubmissionId = null;
  if (!flightState.user) {
    openFlightAuth(createSelectedTrip);
    return;
  }
  await createSelectedTrip();
}

async function createSelectedTrip() {
  try {
    const trip = await flightApi('/trips', {
      method: 'POST',
      body: JSON.stringify({
        origin_id: flightState.places.from.id,
        destination_id: flightState.places.to.id,
        departure_date: flightDate(),
        flight_number: flightState.selected.number,
        schedule_selected: true,
        passenger_count: Math.max(1, counts.reduce((sum, count) => sum + count, 0)),
        flight_class: cls
      })
    });
    flightState.selected = {...flightState.selected, ...trip};
    flightState.tripId = trip.id;
    flightState.status = '';
    go(1);
  } catch (error) {
    flightState.status = error.message;
    go(10);
  }
}

const originalGo = go;
function goBackOneStep() {
  let previous;
  while (pageHistory.length) {
    previous = pageHistory.pop();
    if (previous !== 12) break;
  }
  if (previous !== undefined) {
    originalGo(previous);
    return;
  }
  const fallback = {9: 0, 10: 9, 1: 10, 2: 1, 3: 1, 11: 3, 4: 3, 5: 0, 6: 5, 7: 6, 8: 5, 13: 5, 14: 5, 15: 1};
  originalGo(fallback[page] || 0);
}

go = function (nextPage) {
  if (nextPage === 12) {
    pageHistory.length = 0;
    searchOriginPage = page;
  } else if (page === 12 && nextPage === 10) {
    pageHistory.push(searchOriginPage);
  } else if (nextPage !== page && page !== 12) {
    pageHistory.push(page);
  }
  if (nextPage === 5 && !flightState.user) {
    openFlightAuth(() => originalGo(5));
    return;
  }
  originalGo(nextPage);
};

document.querySelector('.profileIcon').onclick = () => openFlightAuth();

loadMvpForecast = async function () {
  if (!flightState.tripId) return;
  try {
    flightState.weather = await flightApi('/trips/' + flightState.tripId + '/weather');
  } catch (error) {
    flightState.weather = {message: error.message};
  }
  showMvpForecast();
};

showMvpForecast = function () {
  if (!flightState.weather || ![1, 3].includes(page)) return;
  const target = document.querySelector('.weatherCompact');
  const note = document.querySelector('.weatherNote');
  const source = document.querySelector('.compactWeather > small');
  if (target && target.textContent !== flightState.weather.message) target.textContent = flightState.weather.message;
  if (note && note.textContent !== 'Прогноз не показывает статус рейса.') note.textContent = 'Прогноз не показывает статус рейса.';
  if (source && source.textContent !== 'Прогноз погоды') source.textContent = 'Прогноз погоды';
};

completeMvpPurchase = async function () {
  saveCheckoutDraft();
  const email = document.getElementById('checkoutEmail');
  const phone = document.getElementById('checkoutPhone');
  if (!email?.checkValidity()) {
    email?.reportValidity();
    return;
  }
  if (!phone?.checkValidity()) {
    phone?.reportValidity();
    return;
  }
  if (!document.getElementById('c1')?.checked || !document.getElementById('c2')?.checked) {
    showMvpPurchaseError('Отметьте оба демо-согласия.');
    return;
  }
  document.getElementById('mvp-purchase-error')?.remove();
  if (!flightState.user) {
    openFlightAuth(() => completeMvpPurchase());
    return;
  }
  if (!flightState.tripId) {
    showMvpPurchaseError('Сначала выберите рейс из расписания.');
    return;
  }
  const button = document.getElementById('demoCheckoutSubmit');
  if (button) button.disabled = true;
  try {
    if (insured) {
      const result = await flightApi('/trips/' + flightState.tripId + '/policy', {method: 'POST', body: JSON.stringify({product_id: plan})});
      if (!result.id || result.product_id !== plan) throw new Error('Сервер вернул другой продукт.');
      mvpPolicy = {policy_id: result.id, plan_id: result.plan_id, product_id: result.product_id, model_id: result.model_id, rules_version: result.rules_version, price_rub: result.price_rub, product: result.product};
    }
    await flightApi('/trips/' + flightState.tripId + '/complete', {method: 'POST'});
    paid = true;
    policy = insured;
    pageHistory.length = 0;
    go(5);
    pageHistory.length = 0;
  } catch (error) {
    showMvpPurchaseError(error.message);
    if (button) button.disabled = false;
  }
};

const originalAskMvpAssistant = askMvpAssistant;
askMvpAssistant = async function () {
  const question = document.getElementById('msg')?.value.trim();
  if (!question) return;
  const normalized = question.toLowerCase().replaceAll('ё', 'е');
  const asksWeather = /погод|прогноз|мороз|ветер|снег/.test(normalized);
  const asksPossibleDelay = /задерж|отмен|опозд/.test(normalized) && /может|могут|будет|будут|ожида|вероят|риск|случ|возмож/.test(normalized);
  const insuranceQuestion = /покрыва|выплат|компенсац|полис|страхов|вернут|вернуть|возврат|возвращ|возмест|деньг|причин/.test(normalized);
  const asksFlightRisk = (asksWeather || asksPossibleDelay) && !insuranceQuestion;
  if (!flightState.tripId && !asksFlightRisk) return originalAskMvpAssistant();
  history.push({ai: false, text: question});
  const reportedEvent = reportedEventFromQuestion(question);
  if (reportedEvent) {
    eventType = reportedEvent;
    const match = normalized.match(/(\d+)\s*час/);
    if (match && reportedEvent === 'delay') hours = Math.min(72, Number(match[1]));
  }
  const answer = {ai: true, text: asksFlightRisk ? 'Проверяю прогноз…' : 'Проверяю условия…'};
  history.push(answer);
  render();
  try {
    if (asksFlightRisk) {
      const request = {question};
      if (flightState.places.from?.id) request.origin_id = flightState.places.from.id;
      if (flightState.places.to?.id) request.destination_id = flightState.places.to.id;
      const departureDate = flightState.selected?.departure?.slice(0, 10) || flightDate();
      if (departureDate) request.departure_date = departureDate;
      const result = await flightApi('/assistant/flight-advice', {method: 'POST', body: JSON.stringify(request)});
      answer.text = result.answer;
      answer.mode = result.mode || 'LOCAL';
    } else {
      const request = {
        trip_id: flightState.tripId,
        question,
        history: history.slice(0, -2).slice(-12).map(item => ({role: item.ai ? 'assistant' : 'user', content: item.text.replace(/^Ответ\n/, '')}))
      };
      if (mvpPolicy && mvpClaimPreviewRequest && /сумм|расчет|расчёт|результат|выплат|компенсац|почему|объясн|мой случай/i.test(question)) request.claim_request = mvpClaimPreviewRequest;
      const result = await flightApi('/assistant', {method: 'POST', body: JSON.stringify(request)});
      answer.text = `${result.mode === 'GIGACHAT' ? 'GigaChat' : 'По учебным условиям'}: ${result.answer}`;
      answer.mode = result.mode || 'LOCAL';
    }
  } catch (error) {
    answer.text = error instanceof TypeError ? 'Сервер помощника недоступен.' : error.message;
    answer.failedQuestion = question;
  }
  if (chat) render();
};

requestMvpClaimPreview = async function () {
  if (page !== 14 || !mvpPolicy) return;
  const requestId = ++mvpClaimRequestId;
  mvpClaimPreview = null;
  mvpClaimPreviewRequest = null;
  mvpClaimSubmissionId = null;
  showMvpClaimResult(null, 'Проверяем учебные условия…', false);
  const fieldValue = id => {
    const value = document.getElementById(id)?.value;
    return value === undefined || value === '' ? null : value === 'true' ? true : value === 'false' ? false : value;
  };
  const delayMinutes = Number(document.getElementById('mvp-delay-minutes')?.value ?? Math.round(hours * 60));
  const values = {
    event_type: eventType === 'cancel' ? 'cancel' : eventType === 'baggage' ? 'baggage' : 'delay',
    delay_hours: delayMinutes / 60,
    delay_minutes: delayMinutes,
    expenses_rub: expenses,
    carrier_confirmed: fieldValue('mvp-carrier-proof') === true,
    expense_documents: fieldValue('mvp-expense-evidence') === true,
    mode: 'DEMO',
    flight_type: fieldValue('mvp-flight-type'),
    cause: fieldValue('mvp-cause'),
    carrier_proof: fieldValue('mvp-carrier-proof'),
    original_ticket: fieldValue('mvp-original-ticket'),
    boarding_pass: fieldValue('mvp-boarding-pass'),
    registration: fieldValue('mvp-registration'),
    passenger_late: fieldValue('mvp-passenger-late'),
    risk_included: fieldValue('mvp-risk-included'),
    period_ok: fieldValue('mvp-period-ok'),
    territory_ok: fieldValue('mvp-territory-ok'),
    purchase_location_ok: fieldValue('mvp-purchase-location-ok'),
    exclusion_present: fieldValue('mvp-exclusion-present'),
    arrival_only: fieldValue('mvp-arrival-only')
  };
  try {
    const result = await flightApi('/policies/' + mvpPolicy.policy_id + '/claim-preview', {method: 'POST', body: JSON.stringify(values)});
    if (requestId !== mvpClaimRequestId || page !== 14) return;
    mvpClaimPreview = result;
    mvpClaimPreviewRequest = values;
    window.mvpClaimAmount = result.amount ?? result.amount_rub ?? 0;
    const amount = result.amount_rub == null ? null : `${new Intl.NumberFormat('ru-RU',{maximumFractionDigits:0}).format(result.amount_rub)} ₽`;
    const explainableProduct = Boolean(result.product_id);
    const legacyEligible = result.status === 'ELIGIBLE' && (result.amount_rub || 0) > 0;
    showMvpClaimResult(amount, result.explanation, explainableProduct || legacyEligible);
  } catch (error) {
    if (requestId === mvpClaimRequestId && page === 14) showMvpClaimResult(null, error.message, false);
  }
};

submitMvpClaim = async function () {
  if (!mvpPolicy || !mvpClaimPreviewRequest || mvpClaimPreview?.status !== 'ELIGIBLE') {
    showMvpClaimSubmissionError('Сначала получите положительный предварительный расчёт.');
    return;
  }
  const button = document.getElementById('mvp-claim-submit');
  if (button) button.disabled = true;
  mvpClaimSubmissionId ??= crypto.randomUUID();
  try {
    const result = await flightApi('/policies/' + mvpPolicy.policy_id + '/claims', {
      method: 'POST',
      body: JSON.stringify({...mvpClaimPreviewRequest, submission_id: mvpClaimSubmissionId})
    });
    mvpSavedClaim = {claim_id: result.id, amount_rub: result.amount_rub};
    submitted = true;
    go(8);
  } catch (error) {
    showMvpClaimSubmissionError(error.message);
    if (button) button.disabled = false;
  }
};

const originalSuccessPage = successPage;
successPage = function () {
  let html = originalSuccessPage();
  if (!flightState.selected) return html;
  const ticketPrice = Number(flightState.selected.price_estimate_rub) || 0;
  const ticketLabel = ticketPrice ? `${ticketPriceText(ticketPrice)} (ориентир)` : 'цена не рассчитана';
  return html.replace('Заказ успешно оформлен!', 'Учебное оформление завершено')
    .replace('Теперь можете путешествовать спокойнее.', 'Это учебное оформление. Билет не куплен.')
    .replaceAll('S7 3007', esc(flightState.selected.number))
    .replaceAll('Москва — Якутск', `${esc(selectedOrigin())} — ${esc(selectedDestination())}`)
    .replaceAll('24 500 ₽', ticketLabel);
};

printTicket = function () {
  if (!flightState.selected) return;
  const popup = window.open('', '_blank');
  if (!popup) return;
  popup.document.write(`<title>Учебный билет</title><h1>Учебный билет — не действителен</h1><p>${esc(flightState.selected.number)} · ${esc(from)} — ${esc(to)}</p><p>${esc(flightState.selected.departure || flightDate())}</p>`);
  popup.document.close();
  popup.print();
};

calendarTicket = function () {
  const flight = flightState.selected;
  if (!flight?.departure || !flight?.arrival) return;
  const start = flight.departure.replace(/[-:]/g, '').slice(0, 15);
  const end = flight.arrival.replace(/[-:]/g, '').slice(0, 15);
  const content = ['BEGIN:VCALENDAR', 'VERSION:2.0', 'BEGIN:VEVENT', `UID:${flightState.tripId}@travel.local`, `DTSTART:${start}`, `DTEND:${end}`, `SUMMARY:${flight.number} ${selectedOrigin()} — ${selectedDestination()} (учебный рейс)`, 'END:VEVENT', 'END:VCALENDAR'].join('\r\n');
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([content], {type: 'text/calendar'}));
  link.download = 'flight-demo.ics';
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
};

async function restoreFlightAccount() {
  try {
    flightState.user = await flightApi('/auth/me');
    const trips = (await flightApi('/trips')).trips;
    const latest = trips.find(item => item.checkout_completed);
    if (latest) {
      flightState.tripId = latest.id;
      const carrierCode = String(latest.flight_number || '').match(/^[A-Z0-9]{1,2}/)?.[0] || '';
      const carrierByCode = {FV: 'Россия', SU: 'Аэрофлот', DP: 'Победа', S7: 'S7 Airlines', U6: 'Уральские авиалинии', N4: 'Nordwind'};
      flightState.selected = {number: latest.flight_number, carrier: latest.carrier || carrierByCode[carrierCode] || '', departure: latest.departure_at || latest.departure_date + 'T', arrival: latest.arrival_at || '', origin: latest.origin, destination: latest.destination, origin_airport: latest.origin_airport || '', destination_airport: latest.destination_airport || '', price_estimate_rub: latest.ticket_price_estimate_rub, passenger_count: latest.passenger_count || 1, flight_class: latest.flight_class || 'Эконом', flight_source: latest.flight_source};
      paid = true;
      policy = Boolean(latest.policy_id);
      if (latest.plan_id) plan = latest.plan_id;
      if (latest.policy_id) mvpPolicy = {policy_id: latest.policy_id, plan_id: latest.plan_id, product_id: latest.product_id, model_id: latest.model_id, rules_version: latest.rules_version, price_rub: latest.price_rub};
    }
  } catch {
    flightState.user = null;
  }
  render();
}

restoreFlightAccount();

let assistantChats = [];
let assistantChatOwner = null;
let assistantActiveChat = null;

function assistantStorageKey() {
  return 'travel-assistant-chats:' + (flightState.user?.login || 'guest');
}

function loadAssistantChats() {
  const owner = assistantStorageKey();
  if (assistantChatOwner === owner) return;
  assistantChatOwner = owner;
  let stored = null;
  try {
    stored = JSON.parse(localStorage.getItem(owner));
  } catch {}
  assistantChats = Array.isArray(stored?.chats) ? stored.chats.filter(item => item && typeof item.id === 'string' && Array.isArray(item.messages)).map(item => ({
    id: item.id,
    title: typeof item.title === 'string' ? item.title.slice(0, 60) : 'Новый чат',
    messages: item.messages.filter(message => message && typeof message.text === 'string' && typeof message.ai === 'boolean').map(message => ({ai: message.ai, text: message.text.slice(0, 2000), ...(message.mode ? {mode: message.mode} : {})}))
  })) : [];
  if (!assistantChats.length) assistantChats.push({id: crypto.randomUUID(), title: 'Новый чат', messages: []});
  assistantActiveChat = assistantChats.find(item => item.id === stored?.active)?.id || assistantChats[0].id;
  history = [...assistantChats.find(item => item.id === assistantActiveChat).messages];
}

function saveAssistantChat() {
  const active = assistantChats.find(item => item.id === assistantActiveChat);
  if (!active) return;
  active.messages = history.filter(message => message && typeof message.text === 'string' && typeof message.ai === 'boolean').map(message => ({ai: message.ai, text: message.text.slice(0, 2000), ...(message.mode ? {mode: message.mode} : {})}));
  const firstQuestion = active.messages.find(message => !message.ai);
  active.title = firstQuestion ? firstQuestion.text.slice(0, 38) : 'Новый чат';
  try {
    localStorage.setItem(assistantChatOwner, JSON.stringify({active: assistantActiveChat, chats: assistantChats}));
  } catch {}
}

function newAssistantChat() {
  loadAssistantChats();
  saveAssistantChat();
  const current = assistantChats.find(item => item.id === assistantActiveChat);
  if (current?.messages.length) {
    let next = assistantChats.find(item => !item.messages.length);
    if (!next) {
      next = {id: crypto.randomUUID(), title: 'Новый чат', messages: []};
      assistantChats.unshift(next);
    }
    assistantActiveChat = next.id;
  }
  history = [];
  chat = true;
  render();
  document.getElementById('msg')?.focus();
}

function selectAssistantChat(index) {
  loadAssistantChats();
  saveAssistantChat();
  const selected = assistantChats[index];
  if (!selected) return;
  assistantActiveChat = selected.id;
  history = [...selected.messages];
  chat = true;
  render();
  document.getElementById('msg')?.focus();
}

const originalWidget = widget;
widget = function () {
  if (!chat) return originalWidget();
  loadAssistantChats();
  saveAssistantChat();
  const chatOptions = assistantChats.map((item, index) => `<option value="${index}" ${item.id === assistantActiveChat ? 'selected' : ''}>${esc(item.messages.length ? item.title : 'Текущий чат')}</option>`).join('');
  const gigaIcon = '<svg viewBox="0 0 28 28" aria-hidden="true"><path d="M14 0C21.72 0 28 6.26 28 14C28 21.72 21.72 28 14 28C6.26 28 0 21.72 0 14C0 6.26 6.26 0 14 0ZM15.71 1.27C11.59 1.27 7.83 2.97 5.68 5.82C4.75 6.95 4.12 8.21 3.88 9.43C3.82 9.75 3.79 10.05 3.79 10.34C3.79 10.73 3.84 11.11 3.96 11.45C4.4 12.78 5.47 13.85 6.7 14.16C7.2 14.29 7.69 14.34 8.15 14.32L8.27 14.31C11.36 14.06 14.11 12.12 16.4 10.24C17.83 9.04 19.2 7.46 19.29 6.43C17.3 7.4 15.23 8.66 12.86 10.36C12.6 10.55 12.23 10.5 12.04 10.24C10.86 8.72 9.83 7.48 8.8 6.34C8.7 6.23 8.65 6.09 8.65 5.94C8.67 5.78 8.76 5.57 8.89 5.47C12.04 3.1 15.17 1.77 18.21 1.48C17.4 1.34 16.56 1.27 15.71 1.27ZM25.52 10.6C25.17 13.05 23.92 15.08 22.88 16.39C21.27 18.38 19.12 20.09 16.65 21.35C14.21 22.61 11.57 23.36 9.01 23.55C8.58 23.58 8.18 23.59 7.8 23.59C7.35 23.59 6.94 23.57 6.55 23.54C8.6 25.14 11.18 26.1 13.98 26.1C20.65 26.1 26.05 20.69 26.05 14.02C26.05 12.87 25.89 11.75 25.59 10.69C25.56 10.66 25.54 10.63 25.52 10.6Z"/></svg>';
  const messages = history.map((message, index) => {
    if (!message.ai) return `<div class="bubble user">${esc(message.text)}</div>`;
    const answer = message.text.replace(/^Ответ\s*\n?/, '').replace(/^(?:GigaChat|По учебным условиям|Ответ по проверенным условиям):\s*/, '').replace(/\nОснование: «[^»]*»/g, '');
    const sources = (message.sources || []).map(source => `<a href="${esc(source.source_document)}" target="_blank" rel="noopener noreferrer">${esc(source.title || new URL(source.source_document).hostname)} · проверено ${esc(source.checked || '')}</a>`).join('<br>');
    const modeLabel = message.mode === 'GIGACHAT' ? 'Ответ GigaChat' : message.mode === 'FALLBACK' ? 'Резервный ответ по проверенным правилам' : message.mode === 'LOCAL' ? 'Ответ по данным проекта' : '';
    return `<div class="bubble ai"><b>Ответ</b><div>${esc(answer)}</div>${modeLabel ? `<small class="answerMode">${modeLabel}</small>` : ''}${sources ? `<small class="chatSources">Источники:<br>${sources}</small>` : ''}${message.failedQuestion && index === history.length - 1 ? `<button type="button" class="retryBtn" onclick="retryMvpAssistant(${index})">Отправить ещё раз</button>` : ''}</div>`;
  }).join('');
  const claimButton = paid && policy && (eventType === 'delay' || eventType === 'cancel' && plan === 'extended') ? btn('Рассчитать компенсацию', 'calc()') : '';
  const quickQuestions = history.length ? '' : `<div class="supportQuickQuestions"><button onclick="quick('Что покрывает полис?')">Что покрывает полис?</button><button onclick="quick('Как получить выплату?')">Как получить выплату?</button><button onclick="quick('Что делать при задержке рейса?')">Что делать при задержке рейса?</button></div>`;
  return `<button class="floatingAI" aria-label="Закрыть помощника" onclick="closeChat()">×</button><aside class="floatingChat"><div class="chathead"><span class="gigachatBrand" aria-hidden="true">${gigaIcon}</span><div><b>GigaChat</b><small>Отвечу простыми словами за пару секунд</small></div><button class="close" onclick="closeChat()">×</button><button class="newChatIcon" type="button" aria-label="Новый чат" title="Новый чат" onclick="newAssistantChat()">＋</button></div><div class="chatSwitcher"><select id="chatSelect" aria-label="Переключить чат" onchange="selectAssistantChat(Number(this.value))">${chatOptions}</select></div><div id="chatLog">${messages}${claimButton}</div><div class="supportComposer"><div class="chatinput"><input id="msg" name="assistant-question" type="text" autocomplete="off" autocorrect="off" autocapitalize="sentences" spellcheck="false" placeholder="Задайте свой вопрос" onkeydown="if(event.key==='Enter')ask()"><button aria-label="Отправить вопрос" onclick="ask()">➤</button></div>${quickQuestions}</div><small>Чаты сохраняются в этом браузере. Не пишите паспорт и контакты.</small></aside>`;
};

openChat = function () {
  supportNav = false;
  loadAssistantChats();
  chat = true;
  render();
  document.getElementById('msg')?.focus();
};

window.openChatWithQuestion = async function (question) {
  openChat();
  const field = document.getElementById('msg');
  if (!field) return;
  field.value = question;
  await askMvpAssistant();
};

openSupport = function () {
  supportNav = true;
  loadAssistantChats();
  chat = true;
  render();
  document.getElementById('msg')?.focus();
};

closeChat = function () {
  saveAssistantChat();
  chat = false;
  render();
};

const assistantRequest = askMvpAssistant;
askMvpAssistant = async function () {
  loadAssistantChats();
  const targetId = assistantActiveChat;
  const targetHistory = history;
  await assistantRequest();
  const target = assistantChats.find(item => item.id === targetId);
  if (!target) return;
  target.messages = targetHistory.filter(message => message && typeof message.text === 'string' && typeof message.ai === 'boolean').map(message => ({ai: message.ai, text: message.text.slice(0, 2000), ...(message.mode ? {mode: message.mode} : {})}));
  target.title = target.messages.find(message => !message.ai)?.text.slice(0, 38) || 'Новый чат';
  try {
    localStorage.setItem(assistantChatOwner, JSON.stringify({active: assistantActiveChat, chats: assistantChats}));
  } catch {}
  if (chat && assistantActiveChat === targetId && history !== targetHistory) {
    history = [...target.messages];
    render();
  }
};

window.retryMvpAssistant = async function (index) {
  const failed = history[index];
  const question = failed?.failedQuestion;
  const field = document.getElementById('msg');
  if (!question || !field || !failed.ai || index !== history.length - 1) return;
  const start = history[index - 1] && !history[index - 1].ai ? index - 1 : index;
  history.splice(start, index - start + 1);
  field.value = question;
  await askMvpAssistant();
};
