import React, { useEffect, useMemo, useState } from 'react';
import './App.css';
import { api, BACKEND_URL, getStoredToken, setToken } from './api';

function Badge({ tone, children, testId }) {
  const cls =
    tone === 'green'
      ? 'badge badge-green'
      : tone === 'red'
        ? 'badge badge-red'
        : tone === 'yellow'
          ? 'badge badge-yellow'
          : 'badge';
  return (
    <span data-testid={testId} className={cls}>
      {children}
    </span>
  );
}

function fmt(n, d = 2) {
  if (n === null || n === undefined || Number.isNaN(n)) return '—';
  return Number(n).toFixed(d);
}

export default function App() {
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const [authMode, setAuthMode] = useState('login'); // login|register
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [user, setUser] = useState(null);

  const [markets, setMarkets] = useState([]);
  const [settings, setSettings] = useState(null);
  const [status, setStatus] = useState(null);
  const [botState, setBotState] = useState(null);
  const [trades, setTrades] = useState([]);

  const [durationValue, setDurationValue] = useState('');
  const [durationUnit, setDurationUnit] = useState('t');

  const [stakeMode, setStakeMode] = useState('percent_balance'); // percent_balance|fixed
  const [stakePercent, setStakePercent] = useState('');
  const [stakeFixed, setStakeFixed] = useState('');

  const [probThreshold, setProbThreshold] = useState('75');

  const canSave = useMemo(() => {
    if (!settings) return false;
    const dur = Number(durationValue);
    if (!Number.isFinite(dur) || dur <= 0) return false;
    if (!['t', 's', 'm'].includes(durationUnit)) return false;

    const pt = Number(probThreshold);
    if (!Number.isFinite(pt) || pt < 0 || pt > 100) return false;

    if (stakeMode === 'fixed') {
      const fixed = Number(stakeFixed);
      if (!Number.isFinite(fixed) || fixed <= 0) return false;
    } else {
      const stake = Number(stakePercent);
      if (!Number.isFinite(stake) || stake <= 0 || stake > 50) return false;
    }

    return true;
  }, [settings, durationValue, durationUnit, stakeMode, stakePercent, stakeFixed, probThreshold]);

  const botRunning = !!status?.running;

  const loadAll = async () => {
    setError('');
    try {
      const [m, me, s, st, bs, t] = await Promise.all([
        api.markets(),
        api.me(),
        api.getSettings(),
        api.getBotStatus(),
        api.getBotState(),
        api.trades(25),
      ]);
      setMarkets(m.items || []);
      setUser(me);
      setSettings(s);
      setStatus(st);
      setBotState(bs);
      setTrades(t.items || []);

      setDurationValue(String(s.duration));
      setDurationUnit(s.duration_unit);

      setStakeMode(s.stake_mode || 'percent_balance');
      setStakePercent(String(s.stake_percent));
      setStakeFixed(String(s.stake_fixed_amount));

      setProbThreshold(String(Math.round((s.prob_threshold ?? 0.75) * 100)));
    } catch (e) {
      setError(String(e.message || e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    const token = getStoredToken();
    if (token) {
      loadAll();
    } else {
      // still load public markets for selection display later
      api
        .markets()
        .then((m) => setMarkets(m.items || []))
        .catch(() => {});
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const id = setInterval(async () => {
      try {
        if (!getStoredToken()) return;
        const st = await api.getBotStatus();
        setStatus(st);
        const bs = await api.getBotState();
        setBotState(bs);
        const t = await api.trades(25);
        setTrades(t.items || []);
      } catch (e) {
        // keep UI stable; show only when user interacts
      }
    }, 1000);
    return () => clearInterval(id);
  }, []);

  const onSaveSettings = async () => {
    setError('');
    try {
      const next = {
        ...settings,
        duration: Number(durationValue),
        duration_unit: durationUnit,
        stake_mode: stakeMode,
        stake_percent: Number(stakePercent),
        stake_fixed_amount: Number(stakeFixed),
        prob_threshold: Number(probThreshold) / 100,
      };
      const saved = await api.putSettings(next);
      setSettings(saved);
    } catch (e) {
      setError(String(e.message || e));
    }
  };

  const onStart = async () => {
    setError('');
    try {
      await api.startBot(settings.symbol);
      const st = await api.getBotStatus();
      setStatus(st);
    } catch (e) {
      setError(String(e.message || e));
    }
  };

  const onStop = async () => {
    setError('');
    try {
      await api.stopBot();
      const st = await api.getBotStatus();
      setStatus(st);
    } catch (e) {
      setError(String(e.message || e));
    }
  };

  const onChangeSymbol = async (symbol) => {
    setError('');
    try {
      const saved = await api.putSettings({ ...settings, symbol });
      setSettings(saved);
    } catch (e) {
      setError(String(e.message || e));
    }
  };

  const onResume = async () => {
    setError('');
    try {
      await api.resumeBot();
      const st = await api.getBotStatus();
      setStatus(st);
      const bs = await api.getBotState();
      setBotState(bs);
    } catch (e) {
      setError(String(e.message || e));
    }
  };

  const onAuthSubmit = async () => {
    setError('');
    try {
      if (!email || !password) throw new Error('Informe email e senha');
      if (authMode === 'register') {
        await api.register(email, password);
      }
      const tok = await api.login(email, password);
      setToken(tok.access_token);
      setEmail('');
      setPassword('');
      await loadAll();
    } catch (e) {
      setError(String(e.message || e));
    }
  };

  const onLogout = () => {
    setToken('');
    setUser(null);
    setSettings(null);
    setStatus(null);
    setBotState(null);
    setTrades([]);
  };

  if (loading) {
    return (
      <div className="page" data-testid="app-loading">
        <div className="card">
          <div className="title">Trader2026</div>
          <div className="muted">Carregando…</div>
        </div>
      </div>
    );
  }

  if (!getStoredToken() || !user) {
    return (
      <div className="page" data-testid="auth-page">
        <div className="card" style={{ maxWidth: 520, margin: '0 auto' }}>
          <div className="title" data-testid="auth-title">Trader2026</div>
          <div className="subtitle" data-testid="auth-subtitle">
            Faça login para controlar o bot e acessar suas configurações.
          </div>

          {error ? (
            <div className="alert" data-testid="error-alert">
              <div className="alert-title">Erro</div>
              <div className="alert-body">{error}</div>
            </div>
          ) : null}

          <div className="form" data-testid="auth-form">
            <div className="row" style={{ justifyContent: 'flex-start' }}>
              <button
                className={`btn ${authMode === 'login' ? 'btn-secondary' : 'btn-ghost'}`}
                onClick={() => setAuthMode('login')}
                data-testid="auth-mode-login-button"
              >
                Login
              </button>
              <button
                className={`btn ${authMode === 'register' ? 'btn-secondary' : 'btn-ghost'}`}
                onClick={() => setAuthMode('register')}
                data-testid="auth-mode-register-button"
              >
                Criar conta
              </button>
            </div>

            <label className="label">
              <span className="label-text">Email</span>
              <input
                className="input"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="voce@email.com"
                data-testid="auth-email-input"
              />
            </label>

            <label className="label">
              <span className="label-text">Senha</span>
              <input
                className="input"
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="mín. 8 caracteres"
                data-testid="auth-password-input"
              />
            </label>

            <button
              className="btn btn-primary"
              onClick={onAuthSubmit}
              data-testid="auth-submit-button"
            >
              {authMode === 'login' ? 'Entrar' : 'Criar conta e entrar'}
            </button>

            <div className="hint" data-testid="auth-backend-hint">
              Backend: {BACKEND_URL} (use /api/*)
            </div>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="page" data-testid="trader-app">
      <header className="header">
        <div>
          <div className="title" data-testid="app-title">Trader2026</div>
          <div className="subtitle" data-testid="app-subtitle">
            Bot de Rise/Fall (Demo) — Estratégia baseada em Williams %R + filtro de reversão
          </div>
          <div className="hint" data-testid="user-email">Logado como: {user.email}</div>
        </div>

        <div className="header-right">
          <Badge testId="bot-connection-badge" tone={status?.connected ? 'green' : 'red'}>
            {status?.connected ? 'Conectado' : 'Desconectado'}
          </Badge>
          <Badge testId="bot-running-badge" tone={botRunning ? 'green' : 'yellow'}>
            {botRunning ? 'Rodando' : 'Parado'}
          </Badge>
          <button className="btn btn-ghost" onClick={onLogout} data-testid="logout-button">
            Sair
          </button>
        </div>
      </header>

      {error ? (
        <div className="alert" data-testid="error-alert">
          <div className="alert-title">Erro</div>
          <div className="alert-body">{error}</div>
        </div>
      ) : null}

      <main className="grid">
        <section className="card" data-testid="config-card">
          <div className="card-title">Configurações</div>

          <div className="form">
            <label className="label">
              <span className="label-text">Mercado</span>
              <select
                className="input"
                value={settings?.symbol || ''}
                onChange={(e) => onChangeSymbol(e.target.value)}
                disabled={botRunning}
                data-testid="market-select"
              >
                {markets.map((m) => (
                  <option key={m.symbol} value={m.symbol}>
                    {m.name} ({m.symbol})
                  </option>
                ))}
              </select>
              <span className="hint" data-testid="market-hint">
                Dica: pare o bot para trocar o mercado.
              </span>
            </label>

            <div className="row">
              <label className="label" style={{ flex: 1 }}>
                <span className="label-text">Stake</span>
                <div className="row">
                  <select
                    className="input"
                    value={stakeMode}
                    onChange={(e) => setStakeMode(e.target.value)}
                    disabled={botRunning}
                    data-testid="stake-mode-select"
                  >
                    <option value="percent_balance">% do saldo</option>
                    <option value="fixed">Valor fixo</option>
                  </select>

                  {stakeMode === 'fixed' ? (
                    <input
                      className="input"
                      type="number"
                      min="0.01"
                      step="0.01"
                      value={stakeFixed}
                      onChange={(e) => setStakeFixed(e.target.value)}
                      disabled={botRunning}
                      placeholder="ex: 1.00"
                      data-testid="stake-fixed-input"
                    />
                  ) : (
                    <input
                      className="input"
                      type="number"
                      min="0.1"
                      max="50"
                      step="0.1"
                      value={stakePercent}
                      onChange={(e) => setStakePercent(e.target.value)}
                      disabled={botRunning}
                      placeholder="ex: 1.0"
                      data-testid="stake-percent-input"
                    />
                  )}
                </div>
                <span className="hint" data-testid="stake-hint">
                  Use % para gestão de risco automática, ou valor fixo para controle manual.
                </span>
              </label>

              <label className="label" style={{ flex: 1 }}>
                <span className="label-text">Duração</span>
                <div className="row">
                  <input
                    className="input"
                    type="number"
                    min="1"
                    step="1"
                    value={durationValue}
                    onChange={(e) => setDurationValue(e.target.value)}
                    disabled={botRunning}
                    data-testid="duration-value-input"
                  />
                  <select
                    className="input"
                    value={durationUnit}
                    onChange={(e) => setDurationUnit(e.target.value)}
                    disabled={botRunning}
                    data-testid="duration-unit-select"
                  >
                    <option value="t">ticks</option>
                    <option value="s">segundos</option>
                    <option value="m">minutos</option>
                  </select>
                </div>
                <span className="hint" data-testid="duration-hint">
                  Você escolhe valor e unidade.
                </span>
              </label>
            </div>

            <div className="row">
              <label className="label" style={{ flex: 1 }}>
                <span className="label-text">Filtro probabilístico (assertividade)</span>
                <div className="row">
                  <input
                    className="input"
                    type="number"
                    min="0"
                    max="100"
                    step="1"
                    value={probThreshold}
                    onChange={(e) => setProbThreshold(e.target.value)}
                    disabled={botRunning}
                    data-testid="prob-threshold-input"
                  />
                  <div className="input" style={{ display: 'flex', alignItems: 'center' }} data-testid="prob-threshold-suffix">
                    %
                  </div>
                </div>
                <span className="hint" data-testid="prob-threshold-hint">
                  Padrão: 75%. O bot só opera quando o win-rate histórico (por mercado + extremo) estiver acima do limite.
                </span>
              </label>
            </div>

            <div className="actions">
              <button
                className="btn btn-secondary"
                onClick={onSaveSettings}
                disabled={!canSave || botRunning}
                data-testid="save-settings-button"
              >
                Salvar
              </button>

              {!botRunning ? (
                <>
                  <button
                    className="btn btn-primary"
                    onClick={onStart}
                    data-testid="start-bot-button"
                  >
                    Iniciar bot
                  </button>

                  {botState?.should_run ? (
                    <button
                      className="btn btn-ghost"
                      onClick={onResume}
                      data-testid="resume-bot-button"
                    >
                      Retomar
                    </button>
                  ) : null}
                </>
              ) : (
                <button
                  className="btn btn-danger"
                  onClick={onStop}
                  data-testid="stop-bot-button"
                >
                  Parar bot
                </button>
              )}
            </div>

            <div className="note" data-testid="bot-note">
              O bot busca sinais de reversão com alta seletividade: tendência + Williams %R +
              tempo em região extrema + início de retorno do indicador.
            </div>
          </div>
        </section>

        <section className="card" data-testid="live-card">
          <div className="card-title">Status ao vivo</div>

          <div className="kpi-grid">
            <div className="kpi" data-testid="kpi-price">
              <div className="kpi-label">Preço</div>
              <div className="kpi-value">{status?.last_price ? fmt(status.last_price, 4) : '—'}</div>
            </div>
            <div className="kpi" data-testid="kpi-wr">
              <div className="kpi-label">Williams %R</div>
              <div className="kpi-value">{status?.wr !== null && status?.wr !== undefined ? fmt(status.wr, 2) : '—'}</div>
            </div>
            <div className="kpi" data-testid="kpi-trend">
              <div className="kpi-label">Tendência</div>
              <div className="kpi-value">{status?.trend || '—'}</div>
            </div>
            <div className="kpi" data-testid="kpi-extreme">
              <div className="kpi-label">Região extrema</div>
              <div className="kpi-value">{status?.in_extreme || '—'}</div>
              <div className="kpi-sub">{fmt(status?.extreme_seconds, 1)}s (média {fmt(status?.avg_extreme_seconds, 1)}s)</div>
            </div>
            <div className="kpi" data-testid="kpi-prob">
              <div className="kpi-label">Prob. reversão (histórico)</div>
              <div className="kpi-value">{status?.reversal_probability === null || status?.reversal_probability === undefined ? '—' : `${fmt(status.reversal_probability * 100, 1)}%`}</div>
              <div className="kpi-sub">Baseado em trades fechados (win-rate).</div>
            </div>
            <div className="kpi" data-testid="kpi-contract">
              <div className="kpi-label">Contrato ativo</div>
              <div className="kpi-value">{status?.active_contract_id || '—'}</div>
              <div className="kpi-sub">{status?.active_contract_status || ''}</div>
            </div>
          </div>

          <div className="divider" />

          <div className="row" style={{ justifyContent: 'space-between', alignItems: 'center' }}>
            <div>
              <div className="muted" data-testid="last-signal-label">Último sinal</div>
              <div className="mono" data-testid="last-signal-text">{status?.last_signal || '—'}</div>
            </div>
            <div>
              <div className="muted" data-testid="last-error-label">Último erro</div>
              <div className="mono mono-red" data-testid="last-error-text">{status?.last_error || '—'}</div>
            </div>
          </div>
        </section>

        <section className="card" data-testid="trades-card">
          <div className="card-title">Últimas operações</div>

          {trades.length === 0 ? (
            <div className="muted" data-testid="trades-empty">Nenhuma operação ainda.</div>
          ) : (
            <div className="table" data-testid="trades-table">
              <div className="table-head">
                <div>ID</div>
                <div>Mercado</div>
                <div>Direção</div>
                <div>Stake</div>
                <div>Resultado</div>
                <div>Status</div>
              </div>
              {trades.map((t) => (
                <div className="table-row" key={t.id} data-testid={`trade-row-${t.id}`}>
                  <div className="mono">{t.id.slice(0, 8)}</div>
                  <div>{t.symbol}</div>
                  <div>{t.direction}</div>
                  <div>{fmt(t.stake, 2)}</div>
                  <div className={t.profit > 0 ? 'profit profit-pos' : t.profit < 0 ? 'profit profit-neg' : 'profit'}>
                    {t.profit === null || t.profit === undefined ? '—' : fmt(t.profit, 2)}
                  </div>
                  <div>{t.status}</div>
                </div>
              ))}
            </div>
          )}

          <div className="hint" data-testid="trades-hint">
            O histórico (win-rate) é usado como proxy simples de “probabilidade de reversão”.
          </div>
        </section>
      </main>

      <footer className="footer" data-testid="footer">
        <div className="muted" data-testid="footer-backend">
          Backend: {BACKEND_URL} (use /api/*)
        </div>
        <div className="row" style={{ justifyContent: 'flex-end' }}>
          <button className="btn btn-ghost" onClick={loadAll} data-testid="refresh-button">
            Atualizar
          </button>
        </div>
      </footer>
    </div>
  );
}
