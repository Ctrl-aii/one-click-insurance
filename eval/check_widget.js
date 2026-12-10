// Проверка виджета в настоящем браузере с подменой сети. Запуск из корня:
//   NODE_PATH=/opt/npm-tools/node_modules node eval/check_widget.js
// Нужны Playwright и Chrome. Статика отдаётся из frontend/, /api/* подменяется.
const http = require('http');
const fs = require('fs');
const path = require('path');
const { chromium } = require('playwright');
const FRONT = path.resolve(__dirname, '..', 'frontend');
const MODELS = JSON.parse(fs.readFileSync(path.join(FRONT, 'terms', 'demo_models.json'), 'utf8')).models;
const engine = require(path.join(FRONT, 'claims', 'engine.js'));
const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.json': 'application/json' };

function serve() {
  return new Promise(resolve => {
    const server = http.createServer((req, res) => {
      const url = new URL(req.url, 'http://x');
      const file = path.join(FRONT, url.pathname === '/' ? 'index.html' : url.pathname);
      if (!file.startsWith(FRONT) || !fs.existsSync(file)) { res.writeHead(404); return res.end('{}'); }
      res.writeHead(200, { 'Content-Type': TYPES[path.extname(file)] || 'application/octet-stream' });
      res.end(fs.readFileSync(file));
    });
    server.listen(0, () => resolve(server));
  });
}

let failed = 0;
const check = (name, ok, extra) => { console.log(`${ok ? 'OK  ' : 'FAIL'} ${name}${ok ? '' : ' → ' + extra}`); if (!ok) failed += 1; };

(async () => {
  const server = await serve();
  const base = `http://127.0.0.1:${server.address().port}`;
  const browser = await chromium.launch({ executablePath: '/usr/bin/google-chrome', args: ['--no-sandbox'] });
  const errors = [];

  async function open(mock) {
    const page = await browser.newPage();
    page.on('pageerror', e => errors.push(e.message));
    await page.route('**/api/**', mock);
    await page.goto(base + '/');
    await page.waitForSelector('#iw-question');
    return page;
  }
  const json = (route, status, body, delay = 0) =>
    new Promise(r => setTimeout(() => r(route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })), delay));

  // --- вопрос помощнику: ожидание, успех со ссылкой, ошибка и повтор
  let calls = 0;
  let page = await open(async route => {
    const url = route.request().url();
    if (url.endsWith('/api/assistant')) {
      calls += 1;
      const body = route.request().postDataJSON();
      if (calls === 1) return json(route, 200, { answer: 'Ответ на: ' + body.question, source: 'Учебная база условий · demo-v1', topic: 'coverage', link: { title: 'Условия и расчёт выплат', url: 'https://example.org/policy' } }, 600);
      if (calls === 2) return json(route, 503, { detail: 'Учебная база условий пока недоступна.' });
      if (calls === 3) return json(route, 200, { answer: 'Второй ответ', source: 'Учебная база условий · demo-v1', topic: 'payout' });
      return json(route, 200, { answer: 'Повтор удался', source: 'src', topic: 'payout', link: { title: 'x', url: 'javascript:alert(1)' } });
    }
    return route.continue();
  });
  await page.fill('#iw-question', 'Что покрывает демополис?');
  await page.click('#iw-send');
  await page.waitForSelector('.iw-wait');
  check('после «Отправить» виден индикатор ожидания', true);
  check('на время запроса кнопка заблокирована', await page.isDisabled('#iw-send'));
  await page.waitForSelector('.iw-assistant');
  check('ответ выведен', (await page.textContent('.iw-assistant p')).includes('Ответ на: Что покрывает'));
  check('ссылка из ответа показана', (await page.getAttribute('.iw-assistant a', 'href')) === 'https://example.org/policy');
  check('ожидание убрано', (await page.locator('.iw-wait').count()) === 0);
  await page.fill('#iw-question', 'Как считается выплата?');
  await page.click('#iw-send');
  await page.waitForSelector('.iw-error');
  check('ошибка сервера показана сообщением', (await page.textContent('.iw-error p')).includes('недоступна'));
  check('есть кнопка повторной отправки', (await page.locator('.iw-error button').count()) === 1);
  await page.click('.iw-error button');
  await page.waitForFunction(() => document.querySelectorAll('.iw-assistant').length === 2);
  check('повтор отправляет тот же вопрос и показывает ответ', (await page.locator('.iw-assistant p').last().textContent()).includes('Второй'));
  check('после повтора нет дублей вопроса пользователя', (await page.locator('.iw-user').count()) === 2);
  await page.fill('#iw-question', 'ещё вопрос');
  await page.click('#iw-send');
  await page.waitForFunction(() => document.querySelectorAll('.iw-assistant').length === 3);
  check('небезопасная ссылка не выводится', (await page.locator('.iw-assistant a[href^="javascript"]').count()) === 0);
  await page.fill('#iw-question', '   ');
  await page.click('#iw-send');
  check('пустой вопрос не отправляется', (await page.textContent('#iw-ask-hint')).includes('Введите вопрос') && calls === 4);
  await page.close();

  // --- сеть недоступна
  page = await open(route => route.request().url().endsWith('/api/assistant') ? route.abort() : route.continue());
  await page.fill('#iw-question', 'вопрос');
  await page.click('#iw-send');
  await page.waitForSelector('.iw-error');
  check('обрыв сети: сообщение и кнопка повтора', (await page.textContent('.iw-error p')).includes('связаться с сервером') && (await page.locator('.iw-error button').count()) === 1);
  await page.close();

  // --- калькулятор через сервер (подмена считает тем же кодом правил)
  const calcCalls = [];
  const serverMock = route => {
    const url = route.request().url();
    if (url.endsWith('/api/models')) {
      const models = Object.entries(MODELS).filter(([, m]) => m.mode !== 'LIVE_GUARD' && m.card)
        .map(([policy_id, m]) => ({ policy_id, version: m.version, kind: m.kind, currency: m.currency, ...m.card }));
      return json(route, 200, { status: 'PROPOSED', models });
    }
    if (url.endsWith('/api/calc')) {
      const body = route.request().postDataJSON();
      calcCalls.push(body);
      const { policy_id, ...fields } = body;
      return json(route, 200, engine.evaluateClaim(policy_id, { ...engine.buildInputs(fields.delay_minutes, fields.carrier_confirmation), ...fields }, MODELS));
    }
    return route.continue();
  };
  page = await open(serverMock);
  await page.click('#iw-tab-calc');
  await page.waitForSelector('.iw-model');
  check('в сравнении три полиса', (await page.locator('.iw-model').count()) === 3);
  check('форма расчёта скрыта до выбора полиса', await page.isHidden('#iw-calc-form'));
  await page.click('.iw-model:first-of-type');
  await page.waitForSelector('#iw-calc-form:not([hidden])');
  const run = async (hours, minutes, carrier) => {
    await page.fill('#iw-hours', hours); await page.fill('#iw-minutes', minutes);
    await page.setChecked('#iw-carrier', carrier);
    await page.click('#iw-calc-send');
    await page.waitForSelector('.iw-result');
    return page.textContent('.iw-out');
  };
  let out = await run('3', '59', true);
  check('ниже порога (3 ч 59 мин): отказ', out.includes('Выплата не положена') && out.includes('не превышает порог'), out);
  out = await run('4', '0', true);
  check('ровно на пороге (4 ч): отказ', out.includes('Выплата не положена') && out.includes('240'), out);
  out = await run('4', '1', true);
  check('на минуту выше порога: 1 250 ₽', /1\s?250\s₽/.test(out), out);
  out = await run('6', '0', true);
  check('6 ч: 3 750 ₽', /3\s?750\s₽/.test(out), out);
  out = await run('', '', true);
  check('нет времени задержки: «Не хватает данных»', out.includes('Не хватает данных') && out.includes('время задержки'), out);
  out = await run('6', '0', false);
  check('нет подтверждения перевозчика: «Не хватает данных»', out.includes('Не хватает данных') && out.includes('перевозчика'), out);
  check('сервер получил минуты числом, а не строкой', calcCalls.some(c => c.delay_minutes === 240) && calcCalls.some(c => c.delay_minutes === null));
  await page.click('#iw-examples button:nth-child(2)');
  await page.waitForFunction(() => document.querySelector('.iw-out')?.textContent.includes('Выплата не положена'));
  check('пример «ровно на пороге» заполняет форму и считает', (await page.inputValue('#iw-hours')) === '4' && (await page.inputValue('#iw-minutes')) === '0');
  await page.click('.iw-model:nth-of-type(3)');
  await page.click('#iw-examples button:nth-child(3)');
  await page.waitForFunction(() => /80\s\$/.test(document.querySelector('.iw-out')?.textContent || ''));
  check('полис «по расходам»: 40 USD × 2 часа = 80 $', true);
  check('выбор полиса сохранён для помощника', (await page.evaluate(() => window.InsuranceWidget.selectedPolicy)) === 'demo-abs-v1');
  await page.close();

  // --- ошибка сервера в расчёте и расчёт без сервера
  page = await open(route => {
    const url = route.request().url();
    if (url.endsWith('/api/models')) return serverMock(route);
    if (url.endsWith('/api/calc')) return json(route, 500, { detail: 'Внутренняя ошибка расчёта.' });
    return route.continue();
  });
  await page.click('#iw-tab-calc');
  await page.waitForSelector('.iw-model');
  await page.click('.iw-model:first-of-type');
  await page.fill('#iw-hours', '5');
  await page.setChecked('#iw-carrier', true);
  await page.click('#iw-calc-send');
  await page.waitForSelector('.iw-out button');
  check('ошибка расчёта: сообщение и «Повторить»', (await page.textContent('.iw-out')).includes('Внутренняя ошибка расчёта'));
  await page.close();

  page = await open(route => route.request().url().includes('/api/') ? route.abort() : route.continue());
  await page.click('#iw-tab-calc');
  await page.waitForSelector('.iw-model');
  check('без сервера условия берутся из terms/demo_models.json', (await page.locator('.iw-model').count()) === 3);
  await page.click('.iw-model:first-of-type');
  await page.fill('#iw-hours', '6');
  await page.setChecked('#iw-carrier', true);
  await page.click('#iw-calc-send');
  await page.waitForSelector('.iw-result');
  out = await page.textContent('.iw-out');
  check('без сервера расчёт идёт в браузере: 3 750 ₽ и пометка', /3\s?750\s₽/.test(out) && out.includes('в браузере'), out);
  await page.close();

  check('в консоли нет ошибок страницы', errors.length === 0, errors.join('; '));
  await browser.close();
  server.close();
  console.log(failed ? `Провалено проверок: ${failed}` : 'Все проверки виджета пройдены');
  process.exit(failed ? 1 : 0);
})();
