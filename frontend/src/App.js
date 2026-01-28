import React, { useEffect, useMemo, useState } from 'react';
import './App.css';

const BACKEND_URL = process.env.REACT_APP_BACKEND_URL;

async function apiGet(path) {
  const res = await fetch(`${BACKEND_URL}${path}`);
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

async function apiPost(path, body) {
  const res = await fetch(`${BACKEND_URL}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body || {}),
  });
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

async function apiPut(path, body) {
  const res = await fetch(`${BACKEND_URL}${path}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body || {}),
  });
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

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

  const [markets, setMarkets] = useState([]);
  const [settings, setSettings] = useState(null);
  const [status, setStatus] = useState(null);
  const [trades, setTrades] = useState([]);

  const [durationValue, setDurationValue] = useState('');
  const [durationUnit, setDurationUnit] = useState('t');
  const [stakePercent, setStakePercent] = useState('');

  const canSave = useMemo(() => {
    if (!settings) return false;
    const dur = Number(durationValue);
    const stake = Number(stakePercent);
    if (!Number.isFinite(dur) || dur <= 0) return false;
    if (!['t', 's', 'm'].includes(durationUnit)) return false;
    if (!Number.isFinite(stake) || stake <= 0 || stake > 50) return false;
    return true;
  }, [settings, durationValue, durationUnit, stakePercent]);

  const botRunning = !!status?.running;

  const loadAll = async () => {
    setError('');
    try {
      const [m, s, st, t] = await Promise.all([
        apiGet('/api/markets'),
        apiGet('/api/settings'),
        apiGet('/api/bot/status'),
        apiGet('/api/trades?limit=25'),
      ]);
      setMarkets(m.items || []);
      setSettings(s);
      setStatus(st);
      setTrades(t.items || []);

      setDurationValue(String(s.duration));
      setDurationUnit(s.duration_unit);
      setStakePercent(String(s.stake_percent));
    } catch (e) {
      setError(String(e.message || e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadAll();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const id = setInterval(async () => {
      try {
        const st = await apiGet('/api/bot/status');
        setStatus(st);
        const t = await apiGet('/api/trades?limit=25');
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
        stake_percent: Number(stakePercent),
      };
      const saved = await apiPut('/api/settings', next);
      setSettings(saved);
    } catch (e) {
      setError(String(e.message || e));
    }
  };

  const onStart = async () => {
    setError('');
    try {
      await apiPost('/api/bot/start', { symbol: settings.symbol });
      const st = await apiGet('/api/bot/status');
      setStatus(st);
    } catch (e) {
      setError(String(e.message || e));
    }
  };

  const onStop = async () => {
    setError('');
    try {
      await apiPost('/api/bot/stop', {});
      const st = await apiGet('/api/bot/status');
      setStatus(st);
    } catch (e) {
      setError(String(e.message || e));
    }
  };

  const onChangeSymbol = async (symbol) => {
    setError('');
    try {
      const saved = await apiPut('/api/settings', { ...settings, symbol });
      setSettings(saved);
    } catch (e) {
      setError(String(e.message || e));
    }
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

  return (
    <div className="page" data-testid="trader-app">
      <header className="header">
        <div>
          <div className="title" data-testid="app-title">Trader2026</div>
          <div className="subtitle" data-testid="app-subtitle">
            Bot de Rise/Fall (Demo) — Estratégia baseada em Williams %R + filtro de reversão
          </div>
        </div>

        <div className="header-right">
          <Badge
            testId="bot-connection-badge"
            tone={status?.connected ? 'green' : 'red'}
          >
            {status?.connected ? 'Conectado' : 'Desconectado'}
          </Badge>
          <Badge
            testId="bot-running-badge"
            tone={botRunning ? 'green' : 'yellow'}
          >
            {botRunning ? 'Rodando' : 'Parado'}
          </Badge>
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
                <span className="label-text">Stake (% do saldo)</span>
                <input
                  className="input"
                  type="number"
                  min="0.1"
                  max="50"
                  step="0.1"
                  value={stakePercent}
                  onChange={(e) => setStakePercent(e.target.value)}
                  disabled={botRunning}
                  data-testid="stake-percent-input"
                />
                <span className="hint" data-testid="stake-hint">
                  Recomendado manter baixo (ex: 0.5%–2%).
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
                <button
                  className="btn btn-primary"
                  onClick={onStart}
                  data-testid="start-bot-button"
                >
                  Iniciar bot
                </button>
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
        <div className="muted">Backend: {BACKEND_URL} (use /api/*)</div>
        <button className="btn btn-ghost" onClick={loadAll} data-testid="refresh-button">
          Atualizar
        </button>
      </footer>
    </div>
  );
}
