'use strict';
// Offline test of the actual chat HTML generator and storage code; no web/model requests.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const integration = fs.readFileSync(process.argv[2] || path.join(__dirname, '../mvp/integration.js'), 'utf8');
const pick = (first, last) => {
  const a = integration.indexOf(first);
  const b = integration.indexOf(last, a);
  assert.ok(a >= 0 && b > a, first);
  return integration.slice(a, b);
};
const script = new vm.Script([
  pick('function safeCitation(source)', 'let searchOriginPage'),
  pick('let assistantChats = []', 'function newAssistantChat()'),
  pick('const originalWidget = widget;', 'openChat = function ()'),
].join('\n'));
const storage = () => {
  const entries = new Map();
  return {getItem: k => entries.get(k) ?? null, setItem: (k,v) => entries.set(k,v)};
};
const localStorage = storage();
const sessionStorage = storage();
const open = () => {
  const ctx=vm.createContext({localStorage,sessionStorage,URL, crypto:{randomUUID:()=> 'synthetic-chat'},
    chat:true, history:[], chatDraft:'', flightState:{user:null}, paid:false, policy:null, aiConsent:false, widget:()=>'',
    esc: x => String(x).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;'),
  });
  script.runInContext(ctx);
  return ctx;
};
const ctx=open();
ctx.loadAssistantChats();
assert.match(ctx.widget(), /Что покрывает полис/);
const modes=[['GIGACHAT','provider_prose'],['GIGACHAT','provider_comparison_explanation'],
  ['FALLBACK','validation'],['LOCAL','no_consent'],['OTHER','not_configured']];
ctx.history=[{ai:false,text:'Уточните правила'}];
for (const [i,[mode,reason]] of modes.entries()) {
  ctx.history.push({ai:true,mode,reason,text:'Тело сообщения '+i,
    sources:[{title:'Источник прогноза',source_document:'https://open-meteo.com/',checked:'2026-12-19'}]});
}
const bad = /answerMode|Резервный ответ по|Ответ GigaChat|Ответ по данным проекта|Расчёт сервера · пояснение GigaChat|ответ модели не прошёл проверку/;
const immediate=ctx.widget();
assert.doesNotMatch(immediate,bad);
assert.match(immediate,/class="chatSources">Источники:/);
assert.match(immediate,/href="https:\/\/open-meteo\.com\/"/);
const reload=open();
const restored=reload.widget();
for(const html of [immediate,restored]) {
  assert.doesNotMatch(html,bad);
  assert.match(html,/<b>GigaChat<\/b>/);
  assert.match(html,/type="checkbox" id="externalAiConsent"[^>]*> Разрешаю передать GigaChat/);
  assert.equal((html.match(/<b>Ответ<\/b>/g)||[]).length,modes.length);
  for(const [i] of modes.entries()) assert.ok(html.includes('Тело сообщения '+i));
}
assert.deepEqual(JSON.parse(JSON.stringify(reload.history.slice(1).map(m => [m.mode,m.reason]))),modes);
reload.aiConsent=true;
assert.match(reload.widget(), /id="externalAiConsent" checked/);
reload.history.push({ai:true,text:'Сбой сети',failedQuestion:'Уточните правила'});
assert.match(reload.widget(),/Отправить ещё раз/);
console.log('PASS: shared widget markup has no labels in five modes, before and after reload; text, disclosure, citations, retry and stored metadata preserved.');
