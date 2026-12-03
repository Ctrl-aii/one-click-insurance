// Проверяет слияние данных сервера и браузера в api.js. Запуск: node eval/check_api_client.js
const assert = require('assert');
const path = require('path');
const { mergePolicies, mergeClaims } = require(path.join(__dirname, '..', 'api.js'));

const local = [
  { policy_id: 'a', origin: 'Екатеринбург', destination: 'Сочи', passenger_count: 2, created_at: '2026-12-01T10:00:00Z' },
  { policy_id: 'b', browser_demo: true, origin: 'Москва', created_at: '2026-12-03T10:00:00Z' }
];
const remote = [{ policy_id: 'a', flight_id: 'DEMO-1', policy_version: 'demo-v1', created_at: '2026-12-02T10:00:00Z' }];

const merged = mergePolicies(local, remote);
assert.deepStrictEqual(merged.map(item => item.policy_id), ['b', 'a'], 'новые первыми');
const a = merged.find(item => item.policy_id === 'a');
assert.strictEqual(a.stored_in, 'server');
assert.strictEqual(a.flight_id, 'DEMO-1', 'поля сервера главные');
assert.strictEqual(a.passenger_count, 2, 'поля браузера сохраняются');
assert.strictEqual(merged.find(item => item.policy_id === 'b').stored_in, 'browser');

const claims = mergeClaims(
  [{ claim_id: 'c1', created_at: '2026-12-03T10:00:00Z' }, { claim_id: 'c2', created_at: '2026-12-03T11:00:00Z' }],
  [{ claim_id: 'c1', created_at: '2026-12-03T10:00:00Z' }]
);
assert.deepStrictEqual(claims.map(item => item.claim_id), ['c2', 'c1'], 'без дублей, новые первыми');
assert.strictEqual(claims.find(item => item.claim_id === 'c1').stored_in, 'server');
console.log('api.js: слияние данных верно');
