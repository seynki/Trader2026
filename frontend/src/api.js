const BACKEND_URL = process.env.REACT_APP_BACKEND_URL;

function getToken() {
  return localStorage.getItem('trader2026_token') || '';
}

export function setToken(token) {
  if (token) localStorage.setItem('trader2026_token', token);
  else localStorage.removeItem('trader2026_token');
}

export function getStoredToken() {
  return getToken();
}

async function request(path, { method = 'GET', body, auth = true } = {}) {
  const headers = { 'Content-Type': 'application/json' };
  if (auth) {
    const token = getToken();
    if (token) headers.Authorization = `Bearer ${token}`;
  }

  const res = await fetch(`${BACKEND_URL}${path}`, {
    method,
    headers,
    body: body ? JSON.stringify(body) : undefined,
  });

  const text = await res.text();
  let payload;
  try {
    payload = text ? JSON.parse(text) : null;
  } catch (e) {
    payload = text;
  }

  if (!res.ok) {
    const msg = typeof payload === 'string' ? payload : payload?.detail || payload?.message || text;
    const err = new Error(msg || `HTTP ${res.status}`);
    err.status = res.status;
    throw err;
  }
  return payload;
}

export const api = {
  health: () => request('/api/health', { auth: false }),
  markets: () => request('/api/markets', { auth: false }),

  register: (email, password) => request('/api/auth/register', { method: 'POST', body: { email, password }, auth: false }),
  login: (email, password) => request('/api/auth/login', { method: 'POST', body: { email, password }, auth: false }),
  me: () => request('/api/auth/me'),

  getSettings: () => request('/api/settings'),
  putSettings: (settings) => request('/api/settings', { method: 'PUT', body: settings }),

  getBotStatus: () => request('/api/bot/status'),
  getBotState: () => request('/api/bot/state'),
  startBot: (symbol) => request('/api/bot/start', { method: 'POST', body: { symbol } }),
  stopBot: () => request('/api/bot/stop', { method: 'POST', body: {} }),
  resumeBot: () => request('/api/bot/resume', { method: 'POST', body: {} }),

  trades: (limit = 25) => request(`/api/trades?limit=${encodeURIComponent(limit)}`),
};

export { BACKEND_URL };
