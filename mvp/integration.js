const flightState = {
  places: {from: null, to: null},
  flights: [],
  searchComplete: false,
  selected: null,
  tripId: null,
  savedTrips: [],
  tripsError: '',
  tripView: 'list',
  user: null,
  authOpen: false,
  authMode: 'login',
  authPending: false,
  afterAuth: null,
  status: '',
  retrySearch: false,
  weather: null
};

const checkoutDraft = {email:'', phone:''};
let aiConsent=false, chatDraft='';
const focusOrigins = new Map();
const focusables = 'button:not(:disabled),[href],input:not(:disabled),select:not(:disabled),textarea:not(:disabled),summary,[tabindex="0"]';
function rememberOpener(key){
  const el=document.activeElement;
  if (!el || el===document.body) return;
  const selector=el.id?'#'+CSS.escape(el.id):el.classList.length ? el.tagName+'.'+[...el.classList].map(CSS.escape).join('.') : el.tagName;
  focusOrigins.set(key,{selector,index:[...document.querySelectorAll(selector)].indexOf(el),text:el.textContent});
}
function focusOpener(key){
  const o=focusOrigins.get(key); focusOrigins.delete(key); if(!o)return;
  const list=[...document.querySelectorAll(o.selector)];
  (list.find(el=>o.text && el.textContent===o.text) || list[o.index] || list[0])?.focus();
}
function dialogElements(){
  return [...document.querySelectorAll('.overlay .sheet')].filter(el=>el.getClientRects().length);
}
function setupDialogs(){
  for(const sheet of dialogElements()){
    sheet.setAttribute('role','dialog'); sheet.setAttribute('aria-modal','true');
    sheet.setAttribute('aria-label',sheet.querySelector('h2')?.textContent || 'Настройки');
    sheet.querySelector('.close')?.setAttribute('aria-label','Закрыть окно');
  }
}
function enterDialog(){dialogElements().at(-1)?.querySelector(focusables)?.focus();}
document.addEventListener('keydown',e=>{
  const sheet=dialogElements().at(-1);
  if(e.key==='Escape'){
    if(sheet){e.preventDefault(); sheet.querySelector('.close')?.click();}
    else if(chat){e.preventDefault(); closeChat();}
  } else if(sheet && e.key==='Tab'){
    const els=[...sheet.querySelectorAll(focusables)].filter(el=>el.getClientRects().length);
    if(!els.length) return;
    if(!sheet.contains(document.activeElement) || document.activeElement===els[e.shiftKey?0:els.length-1]){
      e.preventDefault(); els[e.shiftKey?els.length-1:0].focus();
    }
  }
});
document.addEventListener('focusin',e=>{
  const sheet=dialogElements().at(-1); if(sheet && !sheet.contains(e.target)) enterDialog();
});
const baseShowModal=showModal,baseCloseModal=closeModal;
showModal=function(kind){rememberOpener('sheet');baseShowModal(kind);enterDialog();};
closeModal=function(){baseCloseModal();focusOpener('sheet');};
function safeCitation(source){
  try{const url=new URL(source.source_document);return url.protocol==='https:' && !url.username && !url.password ? url : null;}catch{return null;}
}


let searchOriginPage = 0;
let weatherRequestVersion = 0;
let weatherScenario = null;
let accountRequestVersion = 0;
let searchVersion = 0;
let flightOperation = null;

const originalHome = home;
home = function () {
  const template = document.createElement('template');
  template.innerHTML = originalHome();
  template.content.querySelectorAll('.originalBanner, .benefits, details').forEach(element => element.remove());

  const heading = template.content.querySelector('.homeheading');
  if (heading) heading.textContent = 'Найдите свой рейс';

  // === Баннер про ИИ-помощника справа от поиска ===
  (function () {
    if (template.content.querySelector('.assistantBanner')) return;

    const searchFields = template.content.querySelector('.searchfields');
    if (!searchFields) return;

    const searchCard = searchFields.closest('section') || searchFields.parentElement;
    if (!searchCard) return;

    const banner = document.createElement('section');
    banner.className = 'assistantBanner';
    banner.innerHTML = `
      <div class="assistantBannerContent">
        <div class="assistantBannerIcon" aria-hidden="true">
          <svg width="24" height="24" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
            <path d="M12 2L14.6 9.4L22 12L14.6 14.6L12 22L9.4 14.6L2 12L9.4 9.4L12 2Z" fill="currentColor"/>
          </svg>
        </div>
        <div class="assistantBannerText">
          <h2>Ваш ИИ-помощник</h2>
          <p>Помогу подобрать рейс, оценить погодные риски и разобраться в условиях страхования.</p>
        </div>
        <button type="button" class="assistantBannerBtn" onclick="typeof openSupport === 'function' ? openSupport() : openChat()">Открыть чат</button>
      </div>
    `;

    const row = document.createElement('div');
    row.className = 'homeSearchRow';
    searchCard.parentNode.insertBefore(row, searchCard);
    row.appendChild(searchCard);
    row.appendChild(banner);
  })();

  const faq = [...template.content.querySelectorAll('section')]
    .find(element => element.querySelector('h2')?.textContent === 'С вас вопросы, с нас ответы');
  faq?.remove();

  return template.innerHTML;
};

function saveCheckoutDraft() {
  const email = document.getElementById('checkoutEmail');
  const phone = document.getElementById('checkoutPhone');
  if (email) checkoutDraft.email = email.value;
  if (phone) checkoutDraft.phone = phone.value;
}

async function flightApi(path, options = {}) {
  let response;
  try {
    response = await fetch('/api/v2' + path, {
      credentials: 'same-origin',
      headers: {'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest'},
      ...options
    });
  } catch {
    throw Object.assign(new Error('Не удалось связаться с сервером. Проверьте соединение и попробуйте ещё раз.'), {status: 0});
  }
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    if (typeof result.detail === 'string') throw Object.assign(new Error(result.detail), {status: response.status});
    if (Array.isArray(result.detail)) {
      const fields = [...new Set(result.detail.map(item => item.loc?.at(-1)).filter(Boolean))];
      if (fields.includes('login') || fields.includes('password')) {
        const messages = [];
        if (fields.includes('login')) messages.push('Проверьте логин: 3-30 символов, латинские буквы, цифры, точка, дефис или подчёркивание.');
        if (fields.includes('password')) messages.push('Пароль должен содержать от 12 до 128 символов.');
        throw new Error(messages.join(' '));
      }
    }
    throw Object.assign(new Error(response.status >= 500 ? 'Сервер временно недоступен. Попробуйте ещё раз.' : 'Не удалось обработать запрос.'), {status: response.status});
  }
  return result;
}

const calendarZone = () => Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
const isoLocalDay = d => [d.getFullYear(), String(d.getMonth()+1).padStart(2,'0'), String(d.getDate()).padStart(2,'0')].join('-');
let chosenDay = '';
const dateLabel = d => d.toLocaleDateString('ru-RU', {day:'numeric', month:'long'});
function flightDate() {
  const today = new Date();
  for (let i=0; i<3; i++){
    const month = new Date(today.getFullYear(), today.getMonth()+i, 1, 12);
    const day = new Date(month.getFullYear(), month.getMonth(), parseInt(date,10), 12);
    if (date && dateLabel(day) === date && isoLocalDay(day) >= isoLocalDay(today) && (!chosenDay || chosenDay === isoLocalDay(day))) return isoLocalDay(day);
  }
  return null;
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
      if (request !== placeRequests[kind] || input.value.trim() !== query) return;
      box.textContent = error.message;
    }
  }, 240);
};

const originalTripPolicyOptions = tripPolicyOptions;
tripPolicyOptions = function () {
  return originalTripPolicyOptions().replace('<span class="tripPolicySelected">✓ Выбрано</span>', '<button class="tripPolicySelected tripPolicyClear" type="button" onclick="clearInsurance()">✓ Выбрано · снять выбор</button>');
};

const originalChooseInsurance = choose;
choose = function (product) {
  if (![1, 3].includes(page)) return originalChooseInsurance(product);
  if (!['ALFA-SR', 'EVRO-SR'].includes(product)) return;
  plan = product;
  insured = true;
  refreshTripInsuranceChoice();
};

function clearInsurance() {
  insured = false;
  refreshTripInsuranceChoice();
}

function refreshTripInsuranceChoice() {
  const cards = [...app.querySelectorAll('.tripPolicyOption')];
  const focusedCard = document.activeElement?.closest('.tripPolicyOption');
  const focusedIndex = cards.indexOf(focusedCard);
  rememberView();
  render();
  if (focusedIndex !== -1) {
    app.querySelectorAll('.tripPolicyOption')[focusedIndex]
      ?.querySelector('button')?.focus({preventScroll: true});
  }
}

const DIRECT_ONLY_NOTICE = 'Перелёты с пересадками недоступны. Выберите прямой рейс или измените дату и маршрут.';
const NO_DIRECT_NOTICE = 'Прямых рейсов на эту дату не найдено. Измените дату или маршрут. Поиск перелётов с пересадками недоступен.';

function isArchivedConnection(trip) {
  return Boolean(trip?.itinerary || trip?.flight_source === 'YANDEX_RASP_CONNECTION');
}

function isDirectSearchResult(flight) {
  return Boolean(flight && !isArchivedConnection(flight) &&
    !['has_transfers','is_transfer','transfer','connection_id','details','legs','segments','transfers','connections','transfer_count','transfers_count']
      .some(key => Array.isArray(flight[key]) ? flight[key].length : flight[key]) &&
    /^[a-f0-9]{64}$/.test(flight.direct_id || '') &&
    typeof flight.number === 'string' && /^[A-Z0-9А-ЯЁ-]{2,12}$/i.test(flight.number.replace(/\s/g,'')));
}

function showDirectSearchNotice() {
  flightOperation = null;
  flightState.afterAuth = null;
  clearViewedTrip();
  flightState.status = DIRECT_ONLY_NOTICE;
  flightState.retrySearch = false;
  flightState.searchComplete = false;
  flightState.flights = [];
  displayRoute(9, true);
}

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
  flightState.retrySearch = false;
  flightState.searchComplete = false;
  flightState.flights = [];
  flightState.selected = null;
  const version = ++searchVersion;
  flightOperation = null;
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
      departure_date: departureDate, calendar_zone: calendarZone()
    });
    const data = await flightApi('/flights?' + query);
    if (version !== searchVersion || page !== 12) return;
    if (!Array.isArray(data.flights) || !['LIVE','UNAVAILABLE'].includes(data.status)) {
      throw Object.assign(new Error('Не удалось получить расписание. Обновите поиск.'), {status: 502});
    }
    flightState.searchComplete = true;
    flightState.retrySearch = data.status === 'UNAVAILABLE';
    // Ignore cached legacy connection arrays and any non-direct row, even if a
    // service response supplies an old flag or ID with incorrect metadata.
    flightState.flights = data.status === 'LIVE' ? data.flights.filter(isDirectSearchResult) : [];
    flightState.status = data.status !== 'LIVE' ? data.message || 'Расписание временно недоступно.' :
      flightState.flights.length ? '' : NO_DIRECT_NOTICE;
    await finishLoadingAnimation();
    if (version === searchVersion && page === 12) go(10);
  } catch (error) {
    if (version !== searchVersion || page !== 12) return;
    flightState.flights = [];
    flightState.searchComplete = true;
    flightState.status = error.message;
    flightState.retrySearch = error.status === 0 || error.status === 408 || error.status === 429 || error.status >= 500;
    await finishLoadingAnimation();
    if (version === searchVersion && page === 12) go(10);
  }
};

calendar = function () {
  const today = new Date(), min = isoLocalDay(today);
  return [0,1,2].map(i => {
    const month = new Date(today.getFullYear(), today.getMonth()+i, 1, 12);
    const count = new Date(month.getFullYear(),month.getMonth()+1,0).getDate();
    const offset = (month.getDay()+6)%7;
    return `<section><h2>${month.toLocaleDateString('ru-RU',{month:'long'})} <small>${month.getFullYear()}</small></h2><div class="days">${'<span></span>'.repeat(offset)}${Array.from({length:count}, (_,j)=>{
      const day=new Date(month.getFullYear(),month.getMonth(),j+1,12), iso=isoLocalDay(day), label=dateLabel(day);
      return `<button data-date="${iso}" class="${chosenDay===iso?'chosen':''}" ${iso<min?'disabled':''} onclick="chooseDay('${iso}','${label}')">${j+1}</button>`;
    }).join('')}</div></section>`;
  }).join('');
};
function chooseDay(iso,label) {
  if (iso >= isoLocalDay(new Date())) { chosenDay=iso; date=label; }
  const scroll = app.querySelector('.monthscroll')?.scrollTop || 0;
  render();
  const months = app.querySelector('.monthscroll');
  if (months) months.scrollTop = scroll;
  app.querySelector(`button[data-date="${iso}"]`)?.focus({preventScroll: true});
}
let calendarStamp=isoLocalDay(new Date());
function refreshCalendar(){
  const stamp=isoLocalDay(new Date());
  if (stamp===calendarStamp) return;
  calendarStamp=stamp;
  if (chosenDay && chosenDay<stamp) { chosenDay=''; date=''; }
  if(modal==='date' || page===0 || page===9) render();
}
function midnightRefresh(){
  const now=new Date(), next=new Date(now.getFullYear(),now.getMonth(),now.getDate()+1);
  setTimeout(()=>{refreshCalendar(); midnightRefresh();}, next-now+40);
}
midnightRefresh();
document.addEventListener('visibilitychange',refreshCalendar);
window.addEventListener('focus',refreshCalendar);

loading = function () {
  return `<section class="sky" style="background-image:url(${pics.sky})">${esc(from)} → ${esc(to)}<br><small>${esc(date)} · ${counts.reduce((sum, count) => sum + count, 0)} пасс · ${esc(cls.toLowerCase())}</small></section><div class="loading"><svg viewBox="0 0 400 100" role="img" aria-label="Самолёт летит по дуге"><path d="M0 95 Q200 -5 400 95" fill="none" stroke="#d5dce5" stroke-width="3"/><path class="progress" d="M0 95 Q200 -5 400 95" fill="none" stroke="#38c96a" stroke-width="3"/><text fill="#38c96a" font-size="22">✈<animateMotion dur="2s" repeatCount="1" fill="freeze" path="M0 95 Q200 -5 400 95"/></text></svg><h2>Ищем рейсы</h2><p>${esc(from)} → ${esc(to)}</p></div>`;
};

// The provider's ISO dates are local to each airport, not to the browser.
function arrivalDate(departure, arrival) {
  const localDate = arrival?.slice(0, 10);
  return localDate && localDate !== departure?.slice(0, 10)
    ? '<small class="arrivalDate">Прилёт ' + esc(localDate) + '</small>' : '';
}

function scheduleCard(flight, index) {
  const departure = flight.departure.replace('T', ' ').slice(0, 16);
  const arrival = flight.arrival ? flight.arrival.replace('T', ' ').slice(0, 16) : '';
  const price = ticketPriceText(flight.price_estimate_rub);
  return card(`<div class="flightTop"><span class="airline">✈</span><div><strong>${esc(flight.carrier || 'Перевозчик не указан')}</strong><small>Рейс ${esc(flight.number)} · ${esc(cls)}</small></div><span class="direct">Прямой</span></div><div class="flightTimes"><div><b>${esc(departure.slice(11))}</b><small>${esc(flight.origin_airport || from)}</small></div><div class="flightLine"><div class="track"><span>✈</span></div><small>По расписанию</small></div><div><b>${esc(arrival.slice(11) || '—')}</b>${arrivalDate(departure, arrival)}<small>${esc(flight.destination_airport || to)}</small></div></div><div class="flightFooter"><span>${esc(departure.slice(0, 10))}</span><span>Билет: ${price} за пассажира · ориентир</span></div>${btn('Выбрать рейс', `selectScheduleFlight(${index})`, 'black')}`, 'flightCard');
}

function ticketPriceText(amount) {
  if (!Number.isFinite(Number(amount)) || Number(amount) <= 0) return 'цена не получена';
  return new Intl.NumberFormat('ru-RU', {maximumFractionDigits: 0}).format(Number(amount)) + ' ₽';
}

function rubText(amount) {
  const value = Number(amount) || 0;
  return new Intl.NumberFormat('ru-RU', {minimumFractionDigits: Number.isInteger(value) ? 0 : 2, maximumFractionDigits: 2}).format(value) + ' ₽';
}

function connectionLegs(itinerary) {
  return itinerary.legs.map((leg, index) => {
    const next = itinerary.legs[index + 1], minutes = itinerary.layovers_minutes[index];
    const layover = next ? `<p><b>Пересадка · ${esc(String(minutes))} мин</b>${leg.destination_airport !== next.origin_airport ? ' · Смена аэропорта: ' + esc(leg.destination_airport) + ' → ' + esc(next.origin_airport) : ''}</p>` : '';
    return `<div class="connectionLeg"><strong>${esc(leg.number)}${leg.carrier ? ' · ' + esc(leg.carrier) : ''}</strong><small>Вылет: ${esc(leg.origin_airport)} · ${esc(weatherTimeLabel(leg.departure, true))}</small><small>Прилёт: ${esc(leg.destination_airport)} · ${esc(weatherTimeLabel(leg.arrival, true))}</small>${layover}</div>`;
  }).join('');
}

function connectionCard(itinerary) {
  const estimate = itinerary.price_estimate_rub ?? flightState.selected?.price_estimate_rub;
  return card(`<div class="flightTop"><span class="airline">✈</span><div><strong>С пересадкой: ${esc(itinerary.transfers.join(', '))}</strong><small>${esc(itinerary.legs.map(l => l.number).join(' + '))}</small></div><span class="direct">С пересадкой</span></div>${connectionLegs(itinerary)}<div class="flightFooter"><span>Билет: ${ticketPriceText(estimate)} за пассажира · ориентир по расстоянию между городами, не тариф</span></div>`, 'flightCard connectionCard');
}

function syncSelectionButtons() {
  const options = flightState.flights;
  app.querySelectorAll('.scheduleResultsGrid button').forEach((button, index) => {
    const busy = flightOperation?.pending && flightOperation.flight === options[index];
    button.disabled = Boolean(busy);
    button.textContent = busy ? 'Выбираем рейс…' : 'Выбрать рейс';
  });
}

function renderScheduleResults() {
  app.innerHTML = btn('‹ Назад', 'go(0)', 'alt') + `<h1>${esc(from)} — ${esc(to)}</h1>` +
    (flightState.status ? card(`<p role="status">${esc(flightState.status)}</p>` + (flightState.retrySearch ? btn('Обновить поиск', 'search()', 'alt') : '')) : '') +
    `<div class="scheduleResultsGrid" data-source="schedule">${flightState.flights.map(scheduleCard).join('')}</div>` +
    '<small>Расписание — от <a href="https://rasp.yandex.ru/" target="_blank" rel="noopener noreferrer">Яндекс.Расписаний</a>. Цены билетов сервис не передаёт: показан расчётный ориентир по расстоянию, не тариф для покупки и не подтверждение наличия мест.</small>' + widget();
}

const originalRoute = route;
function selectedOrigin() {
  return flightState.selected?.origin || from || flightState.selected?.origin_airport || '';
}

function selectedDestination() {
  return flightState.selected?.destination || to || flightState.selected?.destination_airport || '';
}

window.currentAssistantTripContext = function () {
  if (!flightState.selected || !assistantHasFlight()) return null;
  const origin = selectedOrigin();
  const destination = selectedDestination();
  if (!origin || !destination) return null;
  return {
    origin,
    destination,
    departure_date: flightState.selected.departure?.slice(0, 10) || flightDate(),
    flight_number: flightState.selected.number || null
  };
};

route = function () {
  const flight = flightState.selected;
  if (!flight) return originalRoute();
  if (flight.itinerary) return connectionCard(flight.itinerary);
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
  if (!cart) {
    html = html.replace(btn('Продолжить без страховки', 'go(3)'), btn('Перейти к оформлению', 'go(11)'))
      .replace(btn('Перейти в корзину', 'go(3)'), btn('Перейти к оформлению', 'go(11)'));
  }
  if (!flightState.selected) return html;
  html = html.replace('1 пассажир · Эконом', `${Number(flightState.selected.passenger_count) || counts.reduce((sum, count) => sum + count, 0)} пассажир(а) · ${esc(flightState.selected.flight_class || cls)}`);
  const passengerCount = Math.max(1, Number(flightState.selected.passenger_count) || counts.reduce((sum, count) => sum + count, 0));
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
  if (!grid?.querySelector('.tripLeft .flightCard') || !grid.querySelector('.tripRight .compactInsurance')) return;
  grid.classList.add('tripGridBalanced');
}

function arrangeSavedTripGrid() {
  const grid = app.querySelector('.ticketsGrid');
  if (!grid || grid.querySelector('.ticketsLeft')) return;
  const flight = grid.querySelector(':scope > .flightCard');
  const insurance = grid.querySelector(':scope > .ticketInsurance');
  const help = grid.querySelector(':scope > .tripHelp');
  const calculator = grid.querySelector(':scope > .ticketCalculatorCard');
  if (!flight || !insurance || !help) return;
  const left = document.createElement('div');
  const right = document.createElement('div');
  left.className = 'ticketsLeft';
  right.className = 'ticketsRight';
  left.append(flight, help);
  right.append(insurance);
  if (calculator) right.append(calculator);
  grid.append(left, right);
}

function renderAuth() {
  const registering = flightState.authMode === 'register';
  const mode = registering ? 'register' : 'login';
  // This form is a modal, not a child of the redrawn route. Keep its input, focus
  // and status node intact while session/trips/weather requests finish.
  if (document.querySelector('.authSheet')) return;
  const agreement = registering ? `<details class="authAgreement"><summary>Пользовательское соглашение</summary><div class="authAgreementText"><p>СпасибоТревел — учебный демо-сервис. Билеты здесь не покупаются и не бронируются, страховые договоры не оформляются, выплаты не назначаются. Цены, карточки продуктов и расчёты приведены для демонстрации.</p><p>С отдельного согласия тема вопроса и необходимые сведения о выбранном рейсе могут передаваться GigaChat. Полная история чата не передаётся. Не указывайте в чате персональные и конфиденциальные сведения: ФИО, адрес, телефон, электронную почту, паспортные и банковские данные, пароли, сведения о здоровье. Не отправляйте билеты, документы и изображения с такими данными.</p><p>Поля контактов в учебном оформлении остаются в браузере и не отправляются на сервер. Не используйте для аккаунта пароль, который вы применяете в других сервисах.</p><p class="authAgreementDemo">Демо-версия: сайт не оформляет реальные билеты и полисы и не производит выплаты.</p></div></details><label class="authAgreementCheck"><input name="agreement_accepted" type="checkbox" value="true" required><span>Я ознакомился(-ась) с соглашением и принимаю его</span></label>` : '';
  document.getElementById('authLayer').insertAdjacentHTML('beforeend', `<div class="overlay"><div class="sheet travelSheet authSheet"><button class="close" type="button" onclick="closeFlightAuth()">×</button>${flightState.user ? `<h2>Аккаунт СпасибоТревел</h2><p>Вы вошли как ${esc(flightState.user.login)}.</p>${btn('Мои билеты', 'closeFlightAuth();go(5)', 'black')}${btn('Выйти', 'logoutFlight()', 'alt')}` : `<div class="authTabs"><button type="button" class="${registering ? '' : 'isActive'}" onclick="switchFlightAuthMode('login')">Войти</button><button type="button" class="${registering ? 'isActive' : ''}" onclick="switchFlightAuthMode('register')">Регистрация</button></div><h2>${registering ? 'Создать аккаунт' : 'Вход в СпасибоТревел'}</h2><p>${registering ? 'Создайте аккаунт, чтобы сохранять поездки и продолжать оформление.' : 'Войдите в аккаунт или создайте новый, чтобы сохранять поездки.'}</p><form id="flight-auth-form" data-mode="${mode}"><label>Логин<input name="login" autocomplete="username" autocapitalize="none" spellcheck="false" minlength="3" maxlength="30" pattern="(?:[A-Za-z0-9._]|-){3,30}" title="3-30 символов: латинские буквы, цифры, точка, дефис или подчёркивание" required></label><small class="authFieldHint">3-30 символов: латинские буквы, цифры, точка, дефис или подчёркивание.</small><label>Пароль<input name="password" type="password" autocomplete="${registering ? 'new-password' : 'current-password'}" minlength="12" maxlength="128" required></label><small class="authFieldHint">От 12 до 128 символов.</small>${agreement}<button name="mode" value="${mode}" type="submit" class="black">${registering ? 'Создать аккаунт' : 'Войти'}</button></form>${!registering ? '<p class="authRegisterPrompt">Впервые здесь?</p><button type="button" class="authModeSwitch" onclick="switchFlightAuthMode(\'register\')">Создать аккаунт</button>' : '<p class="authRegisterPrompt">Уже есть аккаунт?</p><button type="button" class="authModeSwitch" onclick="switchFlightAuthMode(\'login\')">Войти</button>'}`}<small class="authDemoFooter">Демо-прототип: реальные билеты и страховые полисы не оформляются, выплаты не производятся.</small><p id="flight-auth-status" role="alert" aria-live="polite"></p></div></div>`);
  const form = document.getElementById('flight-auth-form');
  form?.addEventListener('submit', submitFlightAuth);
  form?.addEventListener('invalid', event => {
    const status = document.getElementById('flight-auth-status');
    const field = event.target.name;
    status.textContent = field === 'login' ? 'Логин: от 3 до 30 латинских букв, цифр или знаков . _ -.'
      : field === 'password' ? 'Пароль: от 12 до 128 символов.'
      : 'Для регистрации нужно принять пользовательское соглашение.';
  }, true);
}

function switchFlightAuthMode(mode) {
  const login = document.querySelector('#flight-auth-form [name="login"]')?.value || '';
  if (flightState.authPending) return;
  document.getElementById('authLayer').replaceChildren();
  flightState.authMode = mode === 'register' ? 'register' : 'login';
  render();
  const loginInput = document.querySelector('#flight-auth-form [name="login"]');
  if (loginInput) loginInput.value = login;
}

const originalRender = render;
render = function () {
  originalRender();
  if (page === 5 && flightState.tripView === 'list') {
    renderSavedTripsPage();
    app.insertAdjacentHTML('beforeend', widget());
  }
  if (page === 5 && flightState.tripView === 'detail') app.insertAdjacentHTML('afterbegin', btn('‹ Все поездки', 'showSavedTrips()', 'alt'));
  arrangeTripGrid();
  if (page === 0 || page === 9) {
    if (flightState.status) {
      const notice = document.createElement('p');
      notice.className = 'searchStatus';
      notice.setAttribute('role', 'status');
      notice.textContent = flightState.status;
      app.querySelector('section:has(.searchfields)')?.append(notice);
    }
    const swap = app.querySelector('.swap');
    if (swap) swap.onclick = () => {
      [from, to] = [to, from];
      [flightState.places.from, flightState.places.to] = [flightState.places.to, flightState.places.from];
      flightState.selected = null;
      render();
    };
  }
  if (page === 10) {
    renderScheduleResults();
    syncSelectionButtons();
  }
  if (page === 4) {
    const button = app.querySelector('.confirmActions button[onclick="calendarTicket()"]');
    if (button && !hasCalendarTimes(flightState.selected)) {
      button.disabled = true;
      const note = document.createElement('small');
      note.id = 'calendar-export-note';
      note.textContent = 'Для экспорта в календарь нужны время вылета и время прилёта.';
      button.setAttribute('aria-describedby', note.id);
      button.closest('.confirmActions').after(note);
    }
  }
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
      contact.innerHTML = `<h2>Контактные данные</h2><p>Заполните почту и телефон. Данные нужны только для демонстрации: они не отправляются на сервер и не сохраняются в профиле.</p><label>Почта<input id="checkoutEmail" type="email" name="email" autocomplete="email" placeholder="example@demo.ru" required oninput="checkoutDraft.email=this.value"></label><label>Телефон<input id="checkoutPhone" type="tel" name="tel" autocomplete="tel" placeholder="+7 900 000 00 00" required oninput="checkoutDraft.phone=this.value;this.setCustomValidity('')"></label>`;
      contact.querySelector('#checkoutEmail').value = checkoutDraft.email;
      contact.querySelector('#checkoutPhone').value = checkoutDraft.phone;
      contact.classList.add('checkoutDemoNote');
    }
    if (summary) {
      summary.classList.add('checkoutSummary');
      summary.innerHTML = `<h2>Сумма поездки · ориентир</h2><div class="checkoutPriceLine"><span>Билет · ${passengerCount} пассажир(а)</span><strong>${ticketPrice ? ticketPriceText(ticketTotal) : 'Не рассчитано'}</strong></div><div class="checkoutPriceLine"><span>Учебная страховка</span><strong>${rubText(insuranceTotal)}</strong></div><div class="checkoutPriceLine checkoutTotal"><span>Итого для демо</span><strong>${ticketPrice ? rubText(ticketTotal + insuranceTotal) : 'Цена билета неизвестна'}</strong></div><button id="demoCheckoutSubmit" class="black" type="button" onclick="completeMvpPurchase()">Сохранить поездку и открыть билет</button><small>Контактные данные остаются в этой форме. Цена билета - ориентир; демо не бронирует и не оплачивает билет.</small>`;
    }
  }
  if (page === 5 && paid && policy) {
    const productCard = app.querySelector('.ticketInsurance');
    const ticketsGrid = productCard?.closest('.ticketsGrid');
    if (productCard && ['ALFA-SR', 'EVRO-SR'].includes(plan)) {
      const detailsButton = productCard.querySelector('button');
      const termsSummary = plan === 'ALFA-SR'
        ? '<div class="ticketProductCompactFact"><span>Порог задержки</span><strong>Строго больше 240 минут</strong></div><div class="ticketProductCompactFact"><span>Учебный расчёт</span><strong>1 250 ₽ за полный час начиная с четвёртого · максимум 15 000 ₽</strong></div><small>Отсчёт с четвёртого полного часа - учебная трактовка.</small>'
        : '<div class="ticketProductCompactFact"><span>Порог задержки</span><strong>От 240 минут включительно</strong></div><div class="ticketProductCompactFact"><span>Учебная выплата</span><strong>50 € · общий лимит 50 €</strong></div><small>Применимость зависит от территории полиса; валюта договора не подтверждена.</small>';
      productCard.classList.add('ticketInsuranceCompact');
      productCard.innerHTML = `<div class="ticketInsuranceHead"><h2>Страховка для поездки</h2><span class="tag">Демо</span></div><div class="ticketProductCompactTop"><strong>${planName()}</strong><span>Цена в демо · ${moneyPrice()} ₽</span></div><div class="ticketProductCompactFacts">${termsSummary}</div>`;
      if (detailsButton) {
        detailsButton.textContent = 'Условия карточки';
        productCard.append(detailsButton);
      }
    }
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
  if (page === 5 && paid) arrangeSavedTripGrid();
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
  if (page === 4 && paid) {
    const heading = app.querySelector('.confirmHero h1');
    const intro = app.querySelector('.confirmHero p');
    const confirmation = app.querySelector('.confirmation');
    if (heading) heading.textContent = 'Демо-оформление завершено';
    if (intro) intro.textContent = 'Поездка сохранена. Откройте её в «Моих поездках» или распечатайте демо-билет.';
    if (confirmation && !confirmation.querySelector('.confirmationNotice')) {
      const notice = document.createElement('p');
      notice.className = 'confirmationNotice';
      notice.textContent = 'Билет не оплачен и не даёт права на посадку. Это учебная поездка.';
      app.querySelector('.confirmHero')?.after(notice);
    }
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
    const period = [...app.querySelectorAll('p')].find(item => item.querySelector('b')?.textContent === 'Период поездки');
    if (period?.lastChild) {
      const departure = flightState.selected.departure?.slice(0, 10);
      const arrival = flightState.selected.arrival?.slice(0, 10);
      period.lastChild.textContent = [departure, arrival].filter(Boolean).join(' — ') || 'Даты не сохранены';
    }
  }
  if (flightState.authOpen) renderAuth();
  else document.getElementById('authLayer').replaceChildren();
  setupDialogs();
  showMvpForecast();
  if (!app.querySelector('.floatingAI')) app.insertAdjacentHTML('beforeend', widget());
};

function openFlightAuth(next) {
  rememberOpener('auth');
  if (flightState.authPending) return;
  flightState.afterAuth = next || null;
  flightState.authOpen = true;
  flightState.authMode = 'login';
  render(); enterDialog();
}

function closeFlightAuth() {
  if (flightState.authPending) return;
  flightState.authOpen = false;
  flightState.authMode = 'login';
  flightState.afterAuth = null;
  render(); focusOpener('auth');
}

async function submitFlightAuth(event) {
  event.preventDefault();
  if (flightState.authPending) return;
  const submitter = event.submitter;
  const form = event.currentTarget;
  const status = document.getElementById('flight-auth-status');
  const values = Object.fromEntries(new FormData(form));
  const mode = submitter?.value || form.dataset.mode || 'login';
  values.login = String(values.login).trim();
  if (mode === 'register') values.agreement_accepted = form.elements.agreement_accepted.checked;
  flightState.authPending = true;
  const submit = form.querySelector('[type=submit]');
  submit.disabled = true;
  status.textContent = mode === 'register' ? 'Создаём аккаунт…' : 'Входим…';
  let next;
  try {
    const user = await flightApi('/auth/' + mode, {method: 'POST', body: JSON.stringify(values)});
    // A successful POST alone does not mean the browser accepted the session.
    const session = await flightApi('/auth/me').catch(error => {
      if (error.status === 401) throw new Error('Браузер не сохранил вход. Разрешите файлы cookie для этого сайта и войдите снова.');
      throw error;
    });
    if (session.login !== user.login) throw new Error('Не удалось подтвердить сессию. Войдите снова.');
    accountRequestVersion++;
    if (flightState.user && flightState.user.login !== user.login) clearAccountDraft();
    flightState.user = user;
    aiConsent=false; chatDraft='';
    notifyAssistantSessionChange();
    flightState.authOpen = false;
    next = flightState.afterAuth;
    flightState.afterAuth = null;
    render();
  } catch (error) {
    status.textContent = error.message;
    return;
  } finally {
    flightState.authPending = false;
    submit.disabled = false;
  }
  if (next) await next();
  else focusOpener('auth');
}

// Cookies are shared across tabs; don't leave another tab displaying a former session.
function notifyAssistantSessionChange() {
  try {localStorage.setItem('travel-session-change',crypto.randomUUID());} catch {}
}
window.addEventListener('storage', event=>{
  if(event.key!=='travel-session-change') return;
  ++accountRequestVersion;
  flightState.user=null;
  clearAccountDraft();
  ++navigationGeneration;
  displayRoute(0,true);
  restoreFlightAccount();
});

function clearAccountDraft() {
  ++searchVersion;
  ++weatherRequestVersion;
  weatherScenario = null;
  flightOperation = null;
  for (const kind of ['from', 'to']) {
    ++placeRequests[kind];
    clearTimeout(placeTimers[kind]);
    flightState.places[kind] = null;
  }
  Object.assign(flightState, {
    allTrips: [], savedTrips: [], flights: [], searchComplete: false, selected: null, tripId: null,
    tripsError: '', tripView: 'list', weather: null, status: '', afterAuth: null
  });
  from = to = date = modal = chosenDay = '';
  counts = [1, 0, 0];
  cls = 'Эконом';
  cat = searchOriginPage = 0;
  plan = 'ALFA-SR';
  paid = policy = insured = submitted = delayed = chat = supportNav = false;
  eventType = 'normal';
  hours = 6;
  question = answer = '';
  routeViews.clear();
  aiConsent=false; chatDraft='';
  assistantChats = [];
  assistantChatOwner = assistantActiveChat = null;
  history = [];
  mvpPolicy = mvpSavedClaim = mvpBookingId = mvpForecastState = null;
  checkoutDraft.email = checkoutDraft.phone = '';
  window.resetPayoutCalculator?.();
}

async function logoutFlight() {
  if (flightState.loggingOut) return;
  flightState.loggingOut = true;
  accountRequestVersion++;
  const button = [...document.querySelectorAll('.authSheet button')].find(item => item.textContent === 'Выйти');
  if (button) {
    button.disabled = true;
    button.textContent = 'Выходим…';
  }
  try {
    await flightApi('/auth/logout', {method: 'POST'});
    accountRequestVersion++;
    flightState.user = null;
    clearAccountDraft();
    notifyAssistantSessionChange();
    flightState.loggingOut = false;
    closeFlightAuth();
    ++navigationGeneration;
    displayRoute(0,true);
  } catch (error) {
    flightState.loggingOut = false;
    const status = document.getElementById('flight-auth-status');
    if (status) status.textContent = 'Не удалось выйти. ' + error.message;
    if (button) {
      button.disabled = false;
      button.textContent = 'Выйти';
    }
  }
}

async function selectScheduleFlight(index, legacyConnection = false) {
  const flight = flightState.flights[index];
  if (legacyConnection || (flight && !isDirectSearchResult(flight))) {
    showDirectSearchNotice();
    return;
  }
  if (!flight || flightState.loggingOut || (flightOperation?.pending && flightOperation.flight === flight)) return;
  window.resetPayoutCalculator?.();
  checkoutDraft.email = '';
  checkoutDraft.phone = '';
  flightState.selected = flight;
  flightState.tripId = null;
  flightState.weather = null;
  weatherScenario = null;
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
  const flight = flightState.selected;
  if (!flight || !flightState.user || page !== 10 || flightState.loggingOut) return;
  if (!isDirectSearchResult(flight)) {
    showDirectSearchNotice();
    return;
  }
  const payload = {
    origin_id: flightState.places.from.id,
    destination_id: flightState.places.to.id,
    departure_date: flightDate(), calendar_zone: calendarZone(),
    flight_number: flight.number, direct_id: flight.direct_id,
    schedule_selected: true,
    passenger_count: Math.max(1, counts.reduce((sum, count) => sum + count, 0)),
    flight_class: cls
  };
  const body = JSON.stringify(payload);
  // Keep the operation key after an uncertain network failure, not after
  // a successful selection or a deliberate new search.
  if (flightOperation?.body !== body || flightOperation.flight !== flight) {
    flightOperation = {flight, body, id: crypto.randomUUID(), pending: false};
  }
  const op = flightOperation;
  if (op.pending) return;
  op.pending = true;
  syncSelectionButtons();
  try {
    const trip = await flightApi('/trips', {
      method: 'POST',
      body: JSON.stringify({...payload, operation_id: op.id})
    });
    if (flightOperation !== op || page !== 10 || flightState.selected !== flight) return;
    flightOperation = null;
    if (isArchivedConnection(trip)) {
      showDirectSearchNotice();
      return;
    }
    flightState.selected = savedTripFlight(trip);
    // Keep provider typography only if it denotes the server-confirmed number.
    if (String(flight.number).replace(/\s/g, '').toUpperCase() === trip.flight_number) {
      flightState.selected.number = flight.number;
    }
    flightState.tripId = trip.id;
    flightState.status = '';
    go(1);
  } catch (error) {
    if (flightOperation !== op || page !== 10 || flightState.selected !== flight) return;
    op.pending = false;
    flightState.retrySearch = [409, 503].includes(error.status);
    flightState.status = error.message;
    render();
  }
}

const originalGo = go;
const routePages = ['home','flight','insurance','cart','confirmed','trips','event','claim','payout','search','results','checkout',null,'policy','calculator','compare'];
const routeViews = new Map();
let displayedView = null;
let navigationGeneration=0;
function currentRoute(n){
  const section=routePages[n] || 'home';
  return n===5 && flightState.tripView==='list' ? '/trips' :
    '/' + section + (![0,9,10].includes(n) && flightState.tripId ? '/' + flightState.tripId : '');
}
function rememberView(key=window.history.state?.view){
  if (!key) return;
  const h=window.history;
  const trip=flightState.tripId;
  if (key===h.state?.view && trip && location.hash.endsWith('/'+trip) && !paid && ['ALFA-SR','EVRO-SR'].includes(plan)){
    const choice={trip,product:insured?plan:null};
    if(h.state.choice?.trip!==trip || h.state.choice.product!==choice.product){
      h.replaceState({...h.state,choice},'');
    }
  }
  routeViews.set(key,{plan, insured, trip:flightState.tripId, from,to,date,chosenDay, cls,counts:[...counts],
    places:{...flightState.places}, flights:flightState.flights.filter(isDirectSearchResult),
    searchComplete:flightState.searchComplete, status:flightState.status, retrySearch:flightState.retrySearch});
  if(routeViews.size>80) routeViews.delete(routeViews.keys().next().value);
}
function displayRoute(n,replace=false){
  if (n===12) { originalGo(n);return; }
  if ([0,9,10].includes(n) && flightState.tripId) clearViewedTrip();
  const route=currentRoute(n), h=window.history, old=h.state;
  if(location.hash!=='#'+route || !old?.travel){
    const idx=replace ? (old?.idx||0) : (old?.idx||0)+1;
    h[replace?'replaceState':'pushState']({travel:true,idx,view:crypto.randomUUID()},'', '#'+route);
  }
  displayedView=h.state?.view;
  originalGo(n);
  rememberView();
}
function goBackOneStep(){
  if(window.history.state?.idx>0){window.history.back();return;}
  go(0);
}
go = function(n){
  ++navigationGeneration;
  if(page!==12) rememberView();
  if (page===10 && n!==10) flightOperation=null;
  if(n===5){showSavedTrips();return;}
  if (isArchivedConnection(flightState.selected) && [1,2,3,11,15].includes(n)) {
    if (paid) displayRoute(5, true);
    else showDirectSearchNotice();
    return;
  }
  displayRoute(n);
};
async function restoreRoute(){
  const generation=++navigationGeneration;
  const h=window.history;
  const match=/^#\/([a-z]+)(?:\/([a-f0-9]{32}))?$/.exec(location.hash);
  let n=match?routePages.indexOf(match[1]):0;
  if(n<0) n=0;
  const id=match?.[2], saved=routeViews.get(h.state?.view);
  await restoreFlightAccount();
  if(generation!==navigationGeneration) return;
  if (n===5 || ![0,9,10].includes(n)){
    if(!flightState.user){
      flightState.tripView='list'; originalGo(0);
      openFlightAuth(()=>restoreRoute()); return;
    }
    const trip=id && (flightState.allTrips||[]).find(t=>t.id===id);
    if(!trip || !trip.checkout_completed && [4,5,6,7,8,13,14].includes(n) || !trip.policy_id && [7,8,13,14].includes(n)){
      clearViewedTrip();
      displayRoute(5,true);return;
    }
    if (isArchivedConnection(trip) && !trip.checkout_completed) {
      showDirectSearchNotice();
      return;
    }
    applyTrip(trip);
    if (!trip.checkout_completed){
      const choice=h.state?.choice;
      if(saved?.trip===trip.id){ plan=saved.plan; insured=saved.insured; }
      else if(choice?.trip===trip.id && [null,'ALFA-SR','EVRO-SR'].includes(choice.product)){
        insured=choice.product!==null;
        if(insured) plan=choice.product;
      } else if(n===11){
        // A pasted checkout URL has no policy choice: ask again rather than silently dropping coverage.
        n=1;
      }
    }
    if(trip.checkout_completed && [1,2,3,11,15].includes(n)) n=5;
  }
  if (saved && [0,9,10].includes(n)) {
    ({from,to,date,chosenDay,cls}=saved);
    counts=[...saved.counts];
    Object.assign(flightState,{
      places:{...saved.places}, flights:(saved.flights || []).filter(isDirectSearchResult),
      searchComplete:Boolean(saved.searchComplete), status:saved.status || '', retrySearch:Boolean(saved.retrySearch)
    });
  }
  if (n===10 && !flightState.flights.length && (!saved?.searchComplete || saved.connections?.length)) {
    showDirectSearchNotice();
    return;
  }
  displayRoute(n,true);
  if(id && flightState.tripId===id && [1,3,5].includes(n)) loadMvpForecast();
}
window.addEventListener('popstate', () => {
  // History already points at the destination; save the form under the view being left.
  if ([0,9].includes(page) && routeViews.has(displayedView)) rememberView(displayedView);
  restoreRoute();
});
window.addEventListener('pageshow', event=>{if(event.persisted){originalGo(0);restoreRoute();}});

document.querySelector('.profileIcon').onclick = () => openFlightAuth();

loadMvpForecast = async function () {
  if (!flightState.tripId || flightState.selected?.itinerary) return;
  const tripId = flightState.tripId;
  const version = ++weatherRequestVersion;
  let weather;
  try {
    weather = await flightApi('/trips/' + tripId + '/weather' + (weatherScenario ? '?scenario=' + weatherScenario : ''));
  } catch (error) {
    weather = {status: 'UNAVAILABLE', message: 'Не удалось получить прогноз.', recommendation: 'Проверьте прогноз ближе к вылету. Условия страховок доступны для сравнения.', notice: 'Прогноз не подтверждает задержку рейса.'};
  }
  if (version !== weatherRequestVersion || tripId !== flightState.tripId) return;
  flightState.weather = weather;
  showMvpForecast();
};

function setWeatherScenario(scenario) {
  weatherScenario = ['low', 'medium', 'high', 'unavailable'].includes(scenario) ? scenario : null;
  loadMvpForecast();
}

function weatherTimeLabel(value, includeYear = false) {
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}:\d{2})(?::\d{2})?(Z|[+-]\d{2}:\d{2})$/.exec(value || '');
  return match ? match[3] + '.' + match[2] + (includeYear ? '.' + match[1] : '') + ' ' + match[4] + ' (UTC' + (match[5] === 'Z' ? '+00:00' : match[5]) + ')' : 'Время рейса неизвестно';
}

showMvpForecast = function () {
  if (![1, 3].includes(page) && !(page === 5 && flightState.tripView === 'detail')) return;
  const insurance = app.querySelector('.compactInsurance');
  const forecastHost = app.querySelector('.tripGrid') || (page === 5 ? app.querySelector('.ticketsGrid') : null) || insurance;
  if (!forecastHost) return;
  let hint = app.querySelector('.weatherAdvice');
  if (!hint) {
    hint = document.createElement('aside');
    hint.className = 'weatherAdvice';
    hint.setAttribute('aria-live', 'polite');
    forecastHost.prepend(hint);
  }
  if (hint.parentElement !== forecastHost) forecastHost.prepend(hint);
  if (flightState.selected?.itinerary) {
    hint.textContent = 'Прогноз по каждому участку и аэропорту пересадки пока не рассчитывается.';
    hint.dataset.risk = 'unavailable';
    return;
  }
  const weather = flightState.weather;
  const demoControls = new URLSearchParams(location.search).get('weatherDemo') === '1'
    ? '<div class="weatherDemoControls">' + [['low', 'LOW'], ['medium', 'MEDIUM'], ['high', 'HIGH'], ['unavailable', 'Нет данных']].map(([value, label]) => `<button type="button" class="alt" aria-pressed="${weatherScenario === value}" onclick="setWeatherScenario('${value}')">${label}</button>`).join('') + '</div>' : '';
  const html = weather
    ? `<small>${esc(weather.demo ? 'Демо-сценарий' : 'Прогноз погоды · Open-Meteo')}${weather.checked_at ? ' · получено ' + esc(weatherTimeLabel(weather.checked_at)) : ''}</small><h3>${esc(weather.title || 'Погодная рекомендация')}</h3>${Array.isArray(weather.airports) && weather.airports.some(item => item.risk_factors?.length) ? '<div class="weatherRiskReasons"><strong>Факторы, повлиявшие на оценку</strong>' + weather.airports.filter(item => item.risk_factors?.length).map(item => '<p>' + esc(item.role) + ' · ' + esc(item.airport) + ' — <strong>' + item.risk_factors.map(factor => esc(factor.text)).join('; ') + '</strong></p>').join('') + '</div>' : ''}${Array.isArray(weather.airports) ? '<div class="weatherAirports">' + weather.airports.map(item => `<div class="weatherAirport"><strong>${esc(item.role)} · ${esc(item.airport)} (${esc(item.city)})</strong><small>${item.event_at ? esc(weatherTimeLabel(item.event_at)) : 'Время рейса неизвестно'}${item.window_start ? '<br>Прогноз ±2 часа · ' + esc(weatherTimeLabel(item.window_start)) + ' — ' + esc(weatherTimeLabel(item.window_end)) : ''}</small>${item.available === false && item.reason ? '<p>' + esc(item.reason) + '</p>' : ''}</div>`).join('') + '</div>' : ''}${Array.isArray(weather.airports) ? '' : '<p>' + esc(weather.message) + '</p>'}<p>${esc(weather.recommendation || '')}</p><small>${esc('Это оценка погодных факторов, а не вероятность задержки или отмены рейса. Показаны только факторы, повысившие оценку. Снегопад оценивается по экспериментальным порогам MVP.')}</small>${demoControls}`
    : (!flightState.tripId ? '<p>Для гостя погодная оценка рейса недоступна. Войдите и выберите рейс.</p>' : '<p>Проверяем прогноз для аэропортов вылета и прилёта…</p>') + demoControls;
  if (hint.innerHTML !== html) hint.innerHTML = html;
  hint.dataset.risk = weather?.risk || 'unavailable';
};

completeMvpPurchase = async function () {
  saveCheckoutDraft();
  const email = document.getElementById('checkoutEmail');
  const phone = document.getElementById('checkoutPhone');
  if (!email?.checkValidity()) {
    email?.reportValidity();
    return;
  }
  if (phone) {
    const digits = phone.value.replace(/\D/g, '');
    const valid = /^[+\d\s()\-]+$/.test(phone.value.trim()) && (digits.length === 10 || (digits.length === 11 && /^[78]/.test(digits)));
    phone.setCustomValidity(valid ? '' : 'Введите 10 цифр номера или 11 цифр с кодом +7.');
  }
  if (!phone?.checkValidity()) {
    phone?.reportValidity();
    return;
  }
  document.getElementById('mvp-purchase-error')?.remove();
  if (!flightState.user) {
    openFlightAuth(() => completeMvpPurchase());
    return;
  }
  if (isArchivedConnection(flightState.selected)) {
    showDirectSearchNotice();
    return;
  }
  if (!flightState.tripId) {
    showMvpPurchaseError('Сначала выберите рейс из расписания.');
    return;
  }
  const button = document.getElementById('demoCheckoutSubmit');
  if (button) {
    button.disabled = true;
    button.textContent = 'Сохраняем поездку…';
  }
  const owner = flightState.user;
  const checkoutTrip = flightState.tripId;
  try {
    const checkout = await flightApi('/trips/' + flightState.tripId + '/checkout', {method: 'POST', body: JSON.stringify({product_id: insured ? plan : null})});
    if (owner !== flightState.user || checkoutTrip !== flightState.tripId) return;
    const result = checkout.policy;
    mvpPolicy = result ? {policy_id: result.id, plan_id: result.plan_id, product_id: result.product_id, model_id: result.model_id, rules_version: result.rules_version, price_rub: result.price_rub} : null;
    paid = true;
    policy = insured;
    checkoutDraft.email = '';
    checkoutDraft.phone = '';
      go(4);
    } catch (error) {
    if (owner !== flightState.user || checkoutTrip !== flightState.tripId) return;
    showMvpPurchaseError(error.message);
    if (button) {
      button.disabled = false;
      button.textContent = 'Сохранить поездку и открыть билет';
    }
  }
};

// Client-only identity; not a model input. Pin context before the first await.
function assistantHasFlight() {
  return [1,2,3,4,6,7,8,11,13,14,15].includes(page) ||
    page===5 && flightState.tripView==='detail' || page===10 && !flightState.user && Boolean(flightState.selected);
}
function captureAssistantTurn(entryPoint='chat') {
  const active=assistantHasFlight(), flight=active && flightState.selected;
  const trip=active && flightState.tripId || null;
  const product=active && (mvpPolicy?.product_id || (insured && ['ALFA-SR','EVRO-SR'].includes(plan) ? plan : null)) || null;
  const visible=Boolean(active && app.querySelector('.weatherAdvice') && flightState.weather);
  const token=visible ? flightState.weather?.snapshot_id || null : null;
  const contextKey=JSON.stringify([assistantStorageKey(),trip || (flight ? [flight.number,flight.departure,selectedDestination()] : null),product,token]);
  return {trip,product,visible,token,entryPoint,contextKey,
    turns:history.filter(m=>m.contextKey===contextKey && !m.pending && !m.failedQuestion).slice(-12)
      .map(m=>({role:m.ai?'assistant':'user',content:m.text.replace(/^Ответ\n/,'')}))};
}

const originalAskMvpAssistant = askMvpAssistant;
askMvpAssistant = async function (entryPoint="chat") {
  const turn=captureAssistantTurn(entryPoint);
  const question = document.getElementById('msg')?.value.trim();
  if (!question) return;
  const normalized = question.toLowerCase().replaceAll('ё', 'е');
  const asksWeather = /погод|прогноз|мороз|ветер|снег/.test(normalized);
  const asksPossibleDelay = /задерж|отмен|опозд/.test(normalized) && /может|могут|будет|будут|ожида|вероят|риск|случ|возмож/.test(normalized);
  const insuranceQuestion = /покрыва|выплат|компенсац|полис|страхов|вернут|вернуть|возврат|возвращ|возмест|деньг|причин/.test(normalized);
  const asksFlightRisk = (asksWeather || asksPossibleDelay) && !insuranceQuestion;
  if (!turn.trip && (!asksFlightRisk || window.currentAssistantTripContext())) return originalAskMvpAssistant(turn);
  history.push({ai: false, text: question, contextKey:turn.contextKey});
  const reportedEvent = reportedEventFromQuestion(question);
  if (reportedEvent) {
    eventType = reportedEvent;
    const match = normalized.match(/(\d+)\s*час/);
    if (match && reportedEvent === 'delay') hours = Math.min(72, Number(match[1]));
  }
  const answer = {ai: true, pending:true, contextKey:turn.contextKey, text: asksFlightRisk ? 'Проверяю прогноз…' : 'Проверяю условия…'};
  history.push(answer);
  render();
  try {
    if (asksFlightRisk && !turn.trip) {
      const request = {question, history:turn.turns, external_ai_consent: aiConsent};
      if (flightState.places.from?.id) request.origin_id = flightState.places.from.id;
      if (flightState.places.to?.id) request.destination_id = flightState.places.to.id;
      const departureDate = flightState.selected?.departure?.slice(0, 10) || flightDate();
      if (departureDate) request.departure_date = departureDate;
      const result = await flightApi('/assistant/flight-advice', {method: 'POST', body: JSON.stringify(request)});
      answer.text = result.answer;
      answer.mode = result.mode || 'LOCAL';
      answer.reason=result.mode_reason;
    } else {
      const request = {
        trip_id: turn.trip, external_ai_consent: aiConsent, entry_point:turn.entryPoint,
        weather_visible:turn.visible, weather_snapshot_id:turn.token,
        question, product_id:turn.product, history:turn.turns
      };
      if (mvpPolicy && window.mvpClaimPolicyId === mvpPolicy.policy_id && mvpClaimPreviewRequest && /(?:мой|этот|последн\w*)\s+(?:расч[её]т|результат)|(?:объясн|поясн)\w*.{0,30}(?:расч[её]т|результат|сумм)|почему.{0,30}(?:\d|такая сумма|столько|ноль|нул)/i.test(question)) request.claim_request = mvpClaimPreviewRequest;
      const result = await flightApi('/assistant', {method: 'POST', body: JSON.stringify(request)});
      answer.text = `${result.mode === 'GIGACHAT' ? 'GigaChat' : 'По учебным условиям'}: ${result.answer}`;
      answer.mode = result.mode || 'LOCAL';
      answer.reason=result.mode_reason;
    }
  } catch (error) {
    answer.text = error instanceof TypeError ? 'Сервер помощника недоступен.' : error.message;
    answer.failedQuestion = question;
  }
  answer.pending=false;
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

printTicket = async function () {
  if (!flightState.tripId) return;
  try {
    const response = await fetch('/api/v2/trips/' + encodeURIComponent(flightState.tripId) + '/ticket.pdf', {credentials:'same-origin'});
    if (!response.ok) throw Error();
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement('a');
    link.href = url;
    link.download = 'demo-ticket-' + String(flightState.selected?.number || 'flight').replace(/[^a-z0-9-]/gi,'') + '.pdf';
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
  } catch { alert('Не удалось скачать билет. Войдите в аккаунт и попробуйте ещё раз.'); }
};

function hasCalendarTimes(flight) {
  return [flight?.departure, flight?.arrival].every(value =>
    Boolean(value) && Number.isFinite(Date.parse(value)));
}

calendarTicket = function () {
  const flight = flightState.selected;
  if (!hasCalendarTimes(flight)) return;
  const departure = new Date(flight.departure);
  const arrival = new Date(flight.arrival);
  if (!Number.isFinite(departure.getTime()) || !Number.isFinite(arrival.getTime())) return;
  const utc = value => value.toISOString().replace(/[-:]/g, '').replace(/\.\d{3}Z$/, 'Z');
  const escapeIcs = value => String(value).replace(/\\/g, '\\\\').replace(/\r?\n/g, '\\n').replace(/,/g, '\\,').replace(/;/g, '\\;');
  const legs = flight.itinerary?.legs || [{...flight, origin_airport: selectedOrigin(), destination_airport: selectedDestination()}];
  const events = legs.flatMap((leg, i) => ['BEGIN:VEVENT',
    `UID:${flightState.tripId}${flight.itinerary ? '-' + i : ''}@travel.local`, `DTSTAMP:${utc(new Date())}`,
    `DTSTART:${utc(new Date(leg.departure))}`, `DTEND:${utc(new Date(leg.arrival))}`,
    `SUMMARY:${escapeIcs(`${leg.number} ${leg.origin_airport} — ${leg.destination_airport} (учебный рейс)`)}`, 'END:VEVENT']);
  const content = ['BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//SpasiboTravel//Demo//RU', ...events, 'END:VCALENDAR'].join('\r\n');
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([content], {type: 'text/calendar'}));
  link.download = 'flight-demo.ics';
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
};

async function restoreFlightAccount() {
  if (flightState.loggingOut) return;
  const version = ++accountRequestVersion;
  try {
    const user = await flightApi('/auth/me');
    if (version !== accountRequestVersion) return;
    if (flightState.user && flightState.user.login !== user.login) clearAccountDraft();
    flightState.user = user;
  } catch (error) {
    if (version !== accountRequestVersion) return;
    if (error.status === 401) {
      if (flightState.user) clearAccountDraft();
      flightState.user = null;
      flightState.savedTrips = [];
    }
    flightState.tripsError = error.status === 401 ? '' : error.message;
    render();
    return;
  }
  try {
    const trips = (await flightApi('/trips')).trips;
    if (version !== accountRequestVersion) return;
    flightState.allTrips = trips;
    flightState.savedTrips = trips.filter(item => item.checkout_completed);
    flightState.tripsError = '';
  } catch (error) {
    if (version !== accountRequestVersion) return;
    flightState.tripsError = error.message || 'Не удалось загрузить поездки.';
  }
  render();
}

function clearViewedTrip() {
  flightState.tripView = 'list';
  flightState.tripId = null;
  flightState.selected = null;
  paid = false;
  policy = false;
  insured = false;
  mvpPolicy = null;
  flightState.weather = null;
  weatherScenario = null;
}

async function showSavedTrips() {
  const generation=++navigationGeneration;
  rememberView();
  if (flightState.loggingOut) return;
  clearViewedTrip();
  await restoreFlightAccount();
  if (generation!==navigationGeneration) return;
  if (!flightState.user && !flightState.tripsError) {
    openFlightAuth(showSavedTrips);
    return;
  }
  displayRoute(5);
}

function savedTripFlight(trip) {
  const carrierCode = String(trip.flight_number || '').match(/^[A-Z0-9]{1,2}/)?.[0] || '';
  const carrierByCode = {FV: 'Россия', SU: 'Аэрофлот', DP: 'Победа', S7: 'S7 Airlines', U6: 'Уральские авиалинии', N4: 'Nordwind'};
  return {itinerary: trip.itinerary || null, number: trip.flight_number, carrier: trip.carrier || carrierByCode[carrierCode] || '', departure: trip.departure_at || trip.departure_date + 'T', arrival: trip.arrival_at || '', origin: trip.origin, destination: trip.destination, origin_airport: trip.origin_airport || '', destination_airport: trip.destination_airport || '', price_estimate_rub: trip.ticket_price_estimate_rub, passenger_count: trip.passenger_count || 1, flight_class: trip.flight_class || 'Эконом', flight_source: trip.flight_source};
}

function renderSavedTripsPage() {
  const trips = flightState.savedTrips;
  const cards = trips.map((trip, index) => {
    const flight = savedTripFlight(trip);
    const departure = flight.departure.replace('T', ' ').slice(0, 16);
    const arrival = flight.arrival.replace('T', ' ').slice(0, 16);
    const products = {'ALFA-SR': 'АльфаТревел Классик C', 'EVRO-SR': 'Евроинс', basic: 'Базовый учебный тариф', extended: 'Расширенный учебный тариф'};
    const productName = products[trip.product_id || trip.plan_id] || 'Страховка не выбрана';
    const insurancePrice = trip.price_rub ? ` · ${rubText(trip.price_rub)}` : '';
    return card(`<div class="savedTripHead"><div><h2>${esc(trip.origin)} — ${esc(trip.destination)}</h2><p>${flight.itinerary ? 'С пересадкой · ' : esc(flight.carrier || 'Перевозчик не указан') + ' · рейс '}${esc(flight.number)}</p></div><span class="tag">Сохранена</span></div><div class="savedTripDetails"><span>Вылет</span><strong>${esc(departure || trip.departure_date)}</strong><span>Прилёт</span><strong>${esc(arrival || 'Время не указано')}</strong><span>Билет · ориентир</span><strong>${ticketPriceText(flight.price_estimate_rub)}</strong><span>Страховка</span><strong>${esc(productName + insurancePrice)}</strong></div>${btn('Открыть поездку', `openSavedTrip(${index})`, 'black')}`, 'savedTripCard');
  }).join('');
  app.innerHTML = btn('‹ Назад', 'goBackOneStep()', 'alt') + '<h1>Мои поездки</h1>' + (flightState.tripsError ? card(`<p role="alert">${esc(flightState.tripsError)}</p>${btn('Повторить', 'showSavedTrips()', 'black')}`) : cards ? `<div class="savedTripsGrid">${cards}</div>` : card('Пока нет сохранённых поездок.' + btn('Выбрать билет', 'go(0)', 'black')));
}

function openSavedTrip(index) {
  const trip = flightState.savedTrips[index];
  if (!trip) return;
  rememberView();
  applyTrip(trip);
  displayRoute(5);
  loadMvpForecast();
}

function applyTrip(trip){
  if (flightState.tripId !== trip.id) window.resetPayoutCalculator?.();
  flightState.tripView = 'detail';
  flightState.weather = null;
  weatherScenario = null;
  flightState.tripId = trip.id;
  flightState.selected = savedTripFlight(trip);
  // The selected ticket owns its route and fare; the search form keeps its own draft.
  plan = trip.product_id || trip.plan_id || 'ALFA-SR';
  paid = Boolean(trip.checkout_completed);
  policy = Boolean(trip.policy_id);
  insured = policy;
  mvpPolicy = policy ? {policy_id: trip.policy_id, plan_id: trip.plan_id, product_id: trip.product_id, model_id: trip.model_id, rules_version: trip.rules_version, price_rub: trip.price_rub} : null;
}

queueMicrotask(restoreRoute);

let assistantChats = [];
let assistantChatOwner = null;
let assistantActiveChat = null;

function assistantStorageKey() {
  return 'travel-assistant-chats:' + (flightState.user?.login || 'guest');
}

function storedMessage(message) {
  return {ai:message.ai, text:message.text.slice(0,2000),
    ...(message.mode ? {mode:message.mode} : {}), ...(message.reason ? {reason:message.reason} : {}),
    ...(message.contextKey ? {contextKey:message.contextKey} : {})};
}
function persistAssistantChat(target) {
  try {
    const saved=JSON.parse(localStorage.getItem(assistantChatOwner))?.chats || [];
    const merged=[target,...saved.filter(c=>c.id!==target.id)];
    localStorage.setItem(assistantChatOwner,JSON.stringify({chats:merged}));
    sessionStorage.setItem('active:'+assistantChatOwner,assistantActiveChat);
  } catch {}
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
    messages: item.messages.filter(message => message && typeof message.text === 'string' && typeof message.ai === 'boolean').map(storedMessage)
  })) : [];
  let active=null;
  try {active=sessionStorage.getItem('active:'+owner);} catch {}
  if (!assistantChats.some(item=>item.id===active)) {
    active=crypto.randomUUID(); assistantChats.unshift({id:active,title:'Новый чат',messages:[]});
  }
  assistantActiveChat = active;
  history = [...assistantChats.find(item => item.id === assistantActiveChat).messages];
}

function saveAssistantChat() {
  const active = assistantChats.find(item => item.id === assistantActiveChat);
  if (!active) return;
  active.messages = history.filter(message => message && typeof message.text === 'string' && typeof message.ai === 'boolean').map(storedMessage);
  const firstQuestion = active.messages.find(message => !message.ai);
  active.title = firstQuestion ? firstQuestion.text.slice(0, 38) : 'Новый чат';
  persistAssistantChat(active);
}

function newAssistantChat() {
  chatDraft='';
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
  chatDraft='';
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
    const sources = (message.sources || []).filter(safeCitation).map(source => `<a href="${esc(safeCitation(source).href)}" target="_blank" rel="noopener noreferrer">${esc(source.title || new URL(source.source_document).hostname)} · проверено ${esc(source.checked || '')}</a>`).join('<br>');
    const reasons={validation:'ответ модели не прошёл проверку',provider_unavailable:'сервис модели недоступен',provider_timeout:'модель не ответила вовремя',provider_auth:'провайдер не принял авторизацию',provider_quota:'лимит провайдера исчерпан',provider_protocol:'неверный ответ провайдера',tool_limit:'не удалось завершить запрос к источникам',budget_limit:'достигнут лимит',snapshot_unavailable:'снимок устарел или недоступен',no_displayed_weather:'нет проверенного снимка',not_configured:'модель не настроена',no_consent:'без передачи модели'};
    const modeLabel = message.mode === 'GIGACHAT' ? 'Ответ GigaChat' : message.mode === 'FALLBACK' ? 'Резервный ответ по проверенным правилам' : message.mode === 'LOCAL' ? 'Ответ по данным проекта' : '';
    return `<div class="bubble ai"><b>Ответ</b><div>${esc(answer)}</div>${modeLabel ? `<small class="answerMode">${modeLabel}${reasons[message.reason] ? " · "+reasons[message.reason] : ""}</small>` : ''}${sources ? `<small class="chatSources">Источники:<br>${sources}</small>` : ''}${message.failedQuestion && index === history.length - 1 ? `<button type="button" class="retryBtn" onclick="retryMvpAssistant(${index})">Отправить ещё раз</button>` : ''}</div>`;
  }).join('');
  const claimButton = paid && policy && (eventType === 'delay' || eventType === 'cancel' && plan === 'extended') ? btn('Рассчитать компенсацию', 'calc()') : '';
  const quickQuestions = history.length ? '' : `<div class="supportQuickQuestions"><button onclick="quick('Что покрывает полис?')">Что покрывает полис?</button><button onclick="quick('Как получить выплату?')">Как получить выплату?</button><button onclick="quick('Что делать при задержке рейса?')">Что делать при задержке рейса?</button></div>`;
  return `<button class="floatingAI" aria-label="Закрыть помощника" onclick="closeChat()">×</button><aside class="floatingChat" aria-label="Чат поддержки"><div class="chathead"><span class="gigachatBrand" aria-hidden="true">${gigaIcon}</span><div><b>GigaChat</b><small>Отвечу простыми словами за пару секунд</small></div><button class="close" aria-label="Закрыть чат" onclick="closeChat()">×</button><button class="newChatIcon" type="button" aria-label="Новый чат" title="Новый чат" onclick="newAssistantChat()">＋</button></div><div class="chatSwitcher"><select id="chatSelect" aria-label="Переключить чат" onchange="selectAssistantChat(Number(this.value))">${chatOptions}</select></div><div id="chatLog">${messages}${claimButton}</div><div class="supportComposer"><div class="chatinput"><input id="msg" aria-label="Сообщение" value="${esc(chatDraft)}" oninput="chatDraft=this.value" name="assistant-question" type="text" autocomplete="off" autocorrect="off" autocapitalize="sentences" spellcheck="false" placeholder="Задайте свой вопрос" onkeydown="if(event.key==='Enter')ask()"><button aria-label="Отправить вопрос" onclick="ask()">➤</button></div>${quickQuestions}</div><label class="externalAiChoice"><input type="checkbox" id="externalAiConsent" ${aiConsent?'checked':''} onchange="aiConsent=this.checked;setupMvpAssistantUi()"> Разрешаю передать GigaChat тему вопроса и нужные сведения о выбранном рейсе</label><small>Чаты сохраняются в этом браузере. Не пишите паспорт и контакты.</small></aside>`;
};

openChat = function () {
  if(!chat) rememberOpener('chat');
  supportNav = false;
  loadAssistantChats();
  chat = true;
  render();
  document.getElementById('msg')?.focus();
};

window.openChatWithQuestion = async function (question, entryPoint="chat") {
  openChat();
  const field = document.getElementById('msg');
  if (!field) return;
  field.value = question;
  await askMvpAssistant(entryPoint);
};

openSupport = function () {
  if(!chat) rememberOpener('chat');
  supportNav = true;
  loadAssistantChats();
  chat = true;
  render();
  document.getElementById('msg')?.focus();
};

closeChat = function () {
  saveAssistantChat();
  chatDraft=document.getElementById('msg')?.value || '';
  chat = false;
  render();focusOpener('chat');
};

const assistantRequest = askMvpAssistant;
askMvpAssistant = async function (entryPoint="chat") {
  loadAssistantChats();
  const owner=assistantChatOwner;
  chatDraft='';
  const targetId = assistantActiveChat;
  const targetHistory = history;
  await assistantRequest(entryPoint);
  if (owner!==assistantStorageKey() || owner!==assistantChatOwner) return;
  const target = assistantChats.find(item => item.id === targetId);
  if (!target) return;
  target.messages = targetHistory.filter(message => message && typeof message.text === 'string' && typeof message.ai === 'boolean').map(storedMessage);
  target.title = target.messages.find(message => !message.ai)?.text.slice(0, 38) || 'Новый чат';
  persistAssistantChat(target);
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
function updateMobileViewport() {
  const viewport = window.visualViewport;
  const height = viewport?.height || window.innerHeight;
  document.documentElement.style.setProperty('--mobile-viewport-height', height + 'px');
  document.documentElement.style.setProperty('--mobile-viewport-top', (viewport?.offsetTop || 0) + 'px');
  document.body.classList.toggle('mobileKeyboardOpen', height < window.innerHeight * .75);
}
window.visualViewport?.addEventListener('resize', updateMobileViewport);
window.visualViewport?.addEventListener('scroll', updateMobileViewport);
window.addEventListener('resize', updateMobileViewport);
updateMobileViewport();
