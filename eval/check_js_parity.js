// Проверяет, что браузерный расчёт (claims/engine.js) даёт те же ответы, что и эталоны T01–T48.
// Запуск из корня репозитория: node eval/check_js_parity.js
const fs = require('fs');
const path = require('path');
const root = path.resolve(__dirname, '..');
const { evaluateClaim } = require(path.join(root, 'frontend', 'claims', 'engine.js'));
const models = JSON.parse(fs.readFileSync(path.join(root, 'frontend', 'terms', 'demo_models.json'), 'utf8')).models;
const cases = JSON.parse(fs.readFileSync(path.join(root, 'eval', 'payout_cases.json'), 'utf8')).cases;
let bad = 0;
for (const c of cases) {
  const got = evaluateClaim(c.policy_id, c.inputs, models);
  const ok = got.decision === c.expected.decision && got.amount === c.expected.amount && got.currency === c.expected.currency;
  if (!ok) { bad += 1; console.log(`${c.id} FAIL ожидали ${JSON.stringify(c.expected)} получили ${got.decision} ${got.amount} ${got.currency}`); }
}
console.log(`JS: верно ${cases.length - bad} из ${cases.length}`);
process.exit(bad ? 1 : 0);
