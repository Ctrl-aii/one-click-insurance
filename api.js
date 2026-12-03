/* Общий слой данных сайта. Основной источник — сервер (/api/...).
   Если сервера нет (файл открыт двойным щелчком или сервер не запущен),
   сайт работает на данных из этого браузера. Режим виден внизу страницы. */
(function (root, factory) {
  const api = factory(root);
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.Api = api;
})(typeof self !== 'undefined' ? self : this, function (root) {
  const POLICIES_KEY = 'demo-issued-policies';
  const CLAIMS_KEY = 'demo-claims';
  let statusPromise = null;

  const hasPage = () => typeof root.location !== 'undefined';

  function readLocal(key) {
    for (const name of ['localStorage', 'sessionStorage']) {
      try {
        const value = JSON.parse(root[name].getItem(key) || '[]');
        if (Array.isArray(value) && value.length) return value;
      } catch {
        /* это хранилище недоступно, пробуем следующее */
      }
    }
    return [];
  }

  const time = item => new Date(item.issued_at || item.created_at || 0).getTime();
  const newestFirst = (a, b) => time(b) - time(a);

  /* Данные сервера главные, поля, которых там нет (город, число пассажиров), берём из браузера. */
  function mergePolicies(local, remote) {
    const byId = new Map(remote.map(item => [item.policy_id, item]));
    return local
      .map(item => {
        const server = byId.get(item.policy_id);
        return server
          ? { ...item, ...server, browser_demo: false, stored_in: 'server' }
          : { ...item, stored_in: 'browser' };
      })
      .sort(newestFirst);
  }

  function mergeClaims(local, remote) {
    const seen = new Set(remote.map(item => item.claim_id));
    const own = local
      .filter(item => !seen.has(item.claim_id))
      .map(item => ({ ...item, stored_in: 'browser' }));
    return remote.map(item => ({ ...item, stored_in: 'server' })).concat(own).sort(newestFirst);
  }

  function serverStatus() {
    if (statusPromise) return statusPromise;
    statusPromise = (async () => {
      if (!hasPage() || root.location.protocol === 'file:') return { server: false };
      try {
        const response = await fetch('/api/status', { cache: 'no-store' });
        if (!response.ok) return { server: false };
        return { ...(await response.json()), server: true };
      } catch {
        return { server: false };
      }
    })();
    return statusPromise;
  }

  async function getJson(url) {
    const response = await fetch(url);
    if (!response.ok) throw new Error(`server ${response.status}`);
    return response.json();
  }

  async function policies() {
    const local = readLocal(POLICIES_KEY);
    const status = await serverStatus();
    if (!status.server || !local.length) return mergePolicies(local, []);
    try {
      const ids = local.map(item => encodeURIComponent(item.policy_id)).join(',');
      return mergePolicies(local, await getJson(`/api/policies?ids=${ids}`));
    } catch {
      return mergePolicies(local, []);
    }
  }

  async function claimsFor(policyId) {
    const local = readLocal(CLAIMS_KEY).filter(item => item.policy_id === policyId);
    const status = await serverStatus();
    if (!status.server) return mergeClaims(local, []);
    try {
      return mergeClaims(local, await getJson(`/api/claims?policy_id=${encodeURIComponent(policyId)}`));
    } catch {
      return mergeClaims(local, []);
    }
  }

  function rememberClaim(claim) {
    try {
      const stored = JSON.parse(root.localStorage.getItem(CLAIMS_KEY) || '[]');
      stored.push(claim);
      root.localStorage.setItem(CLAIMS_KEY, JSON.stringify(stored));
    } catch {
      /* хранилище недоступно, ответ уже показан */
    }
  }

  async function showMode() {
    if (!hasPage() || !root.document) return;
    const footer = root.document.querySelector('.footer');
    if (!footer) return;
    const status = await serverStatus();
    const badge = root.document.createElement('span');
    badge.className = `mode-badge ${status.server ? 'is-server' : 'is-browser'}`;
    badge.textContent = status.server ? 'Сервер подключён' : 'Режим без сервера: данные только в этом браузере';
    footer.append(badge);
  }

  if (hasPage() && root.document) {
    if (root.document.readyState === 'loading') root.document.addEventListener('DOMContentLoaded', showMode);
    else showMode();
  }

  return { serverStatus, policies, claimsFor, rememberClaim, mergePolicies, mergeClaims };
});
