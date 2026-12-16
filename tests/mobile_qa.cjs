const fs = require('fs');
const path = require('path');
const os = require('os');
const {spawn} = require('child_process');
(async () => {
const root = path.resolve(__dirname, '..');
const out = path.join(root, 'docs/qa-mobile');
const selectedDate = new Intl.DateTimeFormat('ru-RU',{day:'numeric',month:'long',timeZone:'UTC'}).format(new Date(Date.now()+2*86400000));
const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'insurance-mobile-'));
const chrome = spawn('C:/Program Files/Google/Chrome/Application/chrome.exe', ['--headless=new','--disable-gpu','--no-first-run','--disable-extensions','--remote-debugging-port=9238','--user-data-dir='+profile,'about:blank'], {windowsHide:true,stdio:'ignore'});
const pause = ms => new Promise(resolve=>setTimeout(resolve,ms));
let socket, id=0;
const pending = new Map(), exceptions=[];
async function send(method,params={}) {
  const requestId=++id;
  return new Promise((resolve,reject)=>{
    const timer=setTimeout(()=>{pending.delete(requestId);reject(Error('Timeout '+method));},20000);
    pending.set(requestId,{resolve,reject,timer});
    socket.send(JSON.stringify({id:requestId,method,params}));
  });
}
async function evaluate(expression) {
  const result=await send('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true});
  if(result.exceptionDetails) throw Error(result.exceptionDetails.text+' '+(result.exceptionDetails.exception?.description||''));
  return result.result.value;
}
async function until(expression) {
  for(let n=0;n<60;n++){if(await evaluate(expression))return;await pause(100);}
  throw Error('Condition timed out: '+expression);
}
async function click(selector) { await pause(450);
  const point=await evaluate(`(()=>{const e=document.querySelector(${JSON.stringify(selector)});if(!e)throw Error('Missing button');e.scrollIntoView({block:'center',behavior:'instant'});const r=e.getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()`);
  await send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[point]});
  await send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
  await pause(120);
}
async function fill(selector,value) {
  await evaluate(`(()=>{const e=document.querySelector(${JSON.stringify(selector)});e.value=${JSON.stringify(value)};e.dispatchEvent(new Event('input',{bubbles:true}));})()`);
}
const results=[];
async function capture(name,width) {
  await evaluate('window.scrollTo(0,0)');
  await pause(100);
  const state=await evaluate(`(()=>{const visible=e=>{const r=e.getBoundingClientRect();return r.width&&r.height&&getComputedStyle(e).visibility!=='hidden'};return {page,viewport:{width:innerWidth,height:innerHeight},overflow:document.documentElement.scrollWidth>innerWidth,offscreen:[...document.querySelectorAll('button,input,select,a,section,aside')].filter(visible).filter(e=>{const r=e.getBoundingClientRect();return r.left< -2||r.right>innerWidth+2}).map(e=>({tag:e.tagName,text:e.textContent.slice(0,45),class:e.className,width:Math.round(e.getBoundingClientRect().width)})).slice(0,12),smallInputs:[...document.querySelectorAll('input,select,textarea')].filter(visible).filter(e=>e.type!=='checkbox'&&Number.parseFloat(getComputedStyle(e).fontSize)<16).map(e=>({id:e.id,font:getComputedStyle(e).fontSize})),tinyButtons:[...document.querySelectorAll('button')].filter(visible).filter(e=>e.getBoundingClientRect().height<40).map(e=>e.textContent.slice(0,35)).slice(0,12)}})()`);
  results.push({name,width,...state});
  if(width===375||width===768) {
    const shot=await send('Page.captureScreenshot',{format:'png',captureBeyondViewport:false});
    fs.writeFileSync(path.join(out,name+'-'+width+'.png'),Buffer.from(shot.data,'base64'));
  }
}
try {
  let targets;
  for(let n=0;n<60;n++){try{targets=await(await fetch('http://127.0.0.1:9238/json')).json();break;}catch{await pause(100);}}
  const target=targets.find(t=>t.type==='page');
  socket=new WebSocket(target.webSocketDebuggerUrl);
  await new Promise(resolve=>socket.addEventListener('open',resolve,{once:true}));
  socket.addEventListener('message',event=>{
    const data=JSON.parse(event.data);
    if(data.method==='Runtime.exceptionThrown')exceptions.push(data.params.exceptionDetails.exception?.description||data.params.exceptionDetails.text);
    if(data.id&&pending.has(data.id)){const p=pending.get(data.id);clearTimeout(p.timer);pending.delete(data.id);data.error?p.reject(Error(data.error.message)):p.resolve(data.result);}
  });
  await send('Runtime.enable');
  await send('Page.enable');
  await send('Emulation.setTouchEmulationEnabled',{enabled:true});
  for(const width of [320,375,390,768]) {
    await send('Emulation.setDeviceMetricsOverride',{width,height:812,deviceScaleFactor:1,mobile:true});
    await send('Page.navigate',{url:'http://127.0.0.1:8768/mvp/?weatherDemo=1'});
    await until("typeof flightState!=='undefined'&&typeof render==='function'");
    await pause(150);
    await capture('home',width);
    await evaluate("showModal('date')");
    await capture('calendar',width);
    await evaluate("modal='';render();openFlightAuth();");
    await capture('login',width);
    await evaluate("switchFlightAuthMode('register')");
    await capture('register',width);
    const login='mobile'+width+Date.now();
    await fill('#flight-auth-form [name="login"]',login);
    await fill('#flight-auth-form [name="password"]','Mobile-test-12345');
    await click('#flight-auth-form button[type="submit"]');
    if(await evaluate('Boolean(flightState.user)'))throw Error('Registration accepted without agreement');
    await click('.authAgreementCheck input');
    await click('#flight-auth-form button[type="submit"]');
    await until('Boolean(flightState.user)');
    await evaluate("go(0)");
    await fill('#from','Мо');
    await until("Boolean(document.querySelector('#fromList button'))");
    await capture('city-suggestions',width);
    await click('#fromList button');
    await fill('#to','Санкт');
    await until("Boolean(document.querySelector('#toList button'))");
    await click('#toList button');
    await evaluate("showModal('date')");
    const dayButton=await evaluate(`(()=>{const e=[...document.querySelectorAll('.monthscroll .days button')].find(e=>!e.disabled&&e.getAttribute('onclick').includes(${JSON.stringify(selectedDate)}));if(!e)throw Error('Date outside calendar');e.dataset.qaDay='true';return '[data-qa-day]';})()`);
    await click(dayButton);
    await click('.sheet > button.black');
    await evaluate("showModal('people')");
    await capture('passengers',width);
    await evaluate("closeModal()");
    await click('section:has(.searchfields) > button.black');
    await until('page===10');
    await capture('results',width);
    await click('.scheduleResultsGrid button');
    await until('page===1&&flightState.weather!==null');
    await capture('trip',width);
    await evaluate("setWeatherScenario('high')");
    await until("flightState.weather?.risk==='high'");
    await capture('trip-risk',width);
    await evaluate("go(2)");
    await capture('terms',width);
    await evaluate("go(15)");
    await capture('compare',width);
    await evaluate("go(1);choose('EVRO-SR')");
    await capture('selected',width);
    await evaluate("go(11)");
    await capture('checkout',width);
    await click('#demoCheckoutSubmit');
    if(await evaluate('paid'))throw Error('Checkout accepted empty contacts');
    await fill('#checkoutEmail','mobile@example.test');
    await fill('#checkoutPhone','+7 900 000 00 00');
    await click('#demoCheckoutSubmit');
    await until('paid===true');
    await capture('confirmation',width);
    await evaluate('showSavedTrips()');
    await capture('trips',width);
    await click('.savedTripCard button');
    await until("Boolean(document.querySelector('.ticketsGrid > .weatherAdvice')) && flightState.weather?.risk_level==='LOW'");
    await capture('ticket',width);
    await evaluate("go(14)");
    await capture('calculator',width);
    await fill('#payoutHours','4');
    await fill('#payoutMinutes','0');
    await evaluate("document.getElementById('mvp-carrier-proof').checked=true;document.getElementById('mvp-territory-ok').value='true';document.getElementById('mvp-previous-payout').value='false';document.getElementById('mvp-territory-ok').dispatchEvent(new Event('change',{bubbles:true}))");
    await click('#payoutCalcSubmit');
    await until("document.getElementById('payoutCalcResult').textContent.includes('50')");
    await capture('calculator-result',width);
    await evaluate("openSupport()");
    await until("Boolean(document.getElementById('msg'))");
    await fill('#msg','Какие страховки есть?');
    await click('.chatinput button');
    await until("document.getElementById('chatLog').textContent.includes('Евроинс')");
    await capture('chat',width);
    await send('Emulation.setDeviceMetricsOverride',{width,height:440,deviceScaleFactor:1,mobile:true});
    await capture('chat-keyboard',width);
    const composer=await evaluate("(()=>{const r=document.getElementById('msg').getBoundingClientRect();return {top:r.top,bottom:r.bottom}})()");
    if(composer.top<0||composer.bottom>440)throw Error('Composer outside visible viewport');
    await click('.floatingChat .close');
    await evaluate("logoutFlight()");
    await until('!flightState.user');
    await send('Emulation.setDeviceMetricsOverride',{width,height:812,deviceScaleFactor:1,mobile:true});
    await evaluate("openFlightAuth()");
    await fill('#flight-auth-form [name="login"]',login);
    await fill('#flight-auth-form [name="password"]','Mobile-test-12345');
    await click('#flight-auth-form button[type="submit"]');
    await until('Boolean(flightState.user)');
    await evaluate('showSavedTrips()');
    await until("Boolean(document.querySelector('.savedTripCard'))");
    await capture('login-restored-trips',width);
    await evaluate("go(0);openSupport()");
    await send('Emulation.setDeviceMetricsOverride',{width:812,height:375,deviceScaleFactor:1,mobile:true});
    await capture('chat-landscape',width);
    await evaluate("closeChat();logoutFlight()");
    await until('!flightState.user');
  }
  fs.writeFileSync(path.join(out,'report.json'),JSON.stringify({results,exceptions},null,2));
  const issues=results.filter(r=>r.overflow||r.smallInputs.length||r.tinyButtons.length);
  console.log(JSON.stringify({checks:results.length,exceptions,issues},null,2));
  if(exceptions.length||issues.length)process.exitCode=1;
} catch(error) {
  fs.writeFileSync(path.join(out,'report.json'),JSON.stringify({results,exceptions,error:error.message},null,2));
  console.error(error.stack);console.error(await evaluate("({chat:document.getElementById('chatLog')?.textContent,auth:document.getElementById('flight-auth-status')?.textContent,mode:flightState.authMode})"));process.exitCode=1;
} finally {
  if(socket?.readyState===WebSocket.OPEN){try{await send('Browser.close');}catch{}socket.close();}
  chrome.kill();
}


})().catch(error=>{console.error(error);process.exitCode=1;});






