const fs = require('fs');
const path = require('path');
const cp = require('child_process');
const {pathToFileURL} = require('url');
const {randomUUID} = require('crypto');

const root = path.resolve(__dirname, '..');
const browser = process.argv[2];
if (!browser) throw Error('Pass the Chrome executable path');
const width = Number(process.argv[3] || 1600);
const saved = process.argv[4] === 'saved';
const suffix = (saved ? '-saved' : '') + (width < 781 ? '-mobile' : '');
const fixtures = JSON.parse(fs.readFileSync(path.join(root, 'docs/qa-weather-window/scenarios.json'), 'utf8'));
const id = randomUUID();
const temporary = path.join(root, 'weather-capture-' + id + '.html');
const profile = path.join(root, 'weather-capture-' + id);
try {
  for (const [scenario, weather] of Object.entries(fixtures)) {
    let html = fs.readFileSync(path.join(root, 'mvp/index.html'), 'utf8').replace(/(src|href)="((?:styles|chat|calculator)\.css|(?:app|api|integration|calculator)\.js)/g, '$1="mvp/$2');
    const setup = `<script>window.fetch=async()=>({ok:true,status:200,json:async()=>({configured:false,trips:[]})});</script>`;
    html = html.replace('<script src=', setup + '<script src=');
    html += `<script>setTimeout(()=>{from='Москва';to='Якутск';date='22 декабря';flightState.user={login:'demo'};flightState.tripId='weather-demo';flightState.selected={number:'R3 735',carrier:'Якутия',departure:'2026-12-22T17:30:00+03:00',arrival:'2026-12-23T06:20:00+09:00',origin:'Москва',destination:'Якутск',origin_airport:'Внуково',destination_airport:'Якутск',price_estimate_rub:26000,passenger_count:1,flight_class:'Эконом',flight_source:'YANDEX_RASP'};flightState.weather=${JSON.stringify(weather)};insured=false;paid=false;policy=false;page=1;if(${saved}){paid=true;policy=true;insured=true;plan='ALFA-SR';mvpPolicy={policy_id:'qa',product_id:'ALFA-SR',price_rub:133.3};flightState.tripView='detail';page=5;}render();const hint=document.querySelector('.weatherAdvice');const options=document.querySelector('.tripPolicyOptions')||document.querySelector('.ticketsLeft');const result={scenario:${JSON.stringify(scenario)},hintBeforePolicies:!!(hint.compareDocumentPosition(options)&4),hintAboveColumns:(hint.parentElement.classList.contains('tripGrid')||hint.parentElement.classList.contains('ticketsGrid')),reasonsVisible:!!hint.querySelector('.weatherRiskReasons'),horizontalOverflow:document.documentElement.scrollWidth>innerWidth,bonusVisible:!!document.querySelector('.prime,.bonusBenefit,.originalBanner'),text:hint.textContent,products:options.textContent};const homeMarkup=home();result.homeHasBonus=/бонус|кешбэк|за Спасибо/i.test(homeMarkup);document.body.dataset.qa=JSON.stringify(result);},100);</script>`;
    fs.writeFileSync(temporary, html);
    const screenshot = path.join(root, 'docs/qa-weather-window/' + scenario + suffix + '.png');
    const output = cp.execFileSync(browser, ['--headless=new','--disable-gpu','--disable-background-networking','--no-first-run','--disable-extensions','--user-data-dir=' + profile,'--window-size=' + width + ',1400','--hide-scrollbars','--virtual-time-budget=1500','--screenshot=' + screenshot,'--dump-dom',pathToFileURL(temporary).href], {encoding:'utf8',timeout:30000,stdio:['ignore','pipe','ignore']});
    const match = /data-qa="([^"]+)"/.exec(output);
    if (!match) throw Error('Page did not render for ' + scenario);
    const result = JSON.parse(match[1].replace(/&quot;/g,'"').replace(/&amp;/g,'&'));
    if (result.reasonsVisible !== (['medium','high'].includes(scenario))) throw Error('Risk reasons mismatch: ' + scenario);
    if (!result.hintBeforePolicies || !result.hintAboveColumns || result.horizontalOverflow || result.bonusVisible || result.homeHasBonus || !result.text.includes('Демо-сценарий')) throw Error('UI check failed: ' + JSON.stringify(result));
    fs.writeFileSync(path.join(root, 'docs/qa-weather-window/' + scenario + suffix + '.json'), JSON.stringify(result,null,2));
    console.log(scenario + ' OK');
  }
} finally {
  fs.rmSync(temporary,{force:true});
  if (path.dirname(profile) === root && path.basename(profile) === 'weather-capture-' + id) fs.rmSync(profile,{recursive:true,force:true,maxRetries:5,retryDelay:200});
}
