import type {
  BacktestResponse,
  DisciplineTemplate,
  IntradayGuardrails,
  KlineBar,
  PositionItem,
  RadarReportData,
  ScreenedCandidateItem,
  StrategyInfo,
  SystemStatusResponse,
} from '../types/api';

const STORAGE_URL_KEY = 'alphaguard_server_url';
const STORAGE_TOKEN_KEY = 'alphaguard_access_token';
const DEFAULT_SERVER_URL = 'http://127.0.0.1:8000';

export interface ConnectionConfig {
  serverUrl: string;
  accessToken: string;
}

export function getConnectionConfig(): ConnectionConfig {
  const rawUrl = localStorage.getItem(STORAGE_URL_KEY) || DEFAULT_SERVER_URL;
  const serverUrl = rawUrl.trim().replace(/\/+$/, '') || DEFAULT_SERVER_URL;
  const accessToken = localStorage.getItem(STORAGE_TOKEN_KEY) || '';
  return { serverUrl, accessToken };
}

export function saveConnectionConfig(serverUrl: string, accessToken: string): ConnectionConfig {
  const cleanedUrl = serverUrl.trim().replace(/\/+$/, '') || DEFAULT_SERVER_URL;
  const cleanedToken = accessToken.trim();
  localStorage.setItem(STORAGE_URL_KEY, cleanedUrl);
  localStorage.setItem(STORAGE_TOKEN_KEY, cleanedToken);
  window.dispatchEvent(new CustomEvent('alphaguard-config-changed'));
  return { serverUrl: cleanedUrl, accessToken: cleanedToken };
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const { serverUrl, accessToken } = getConnectionConfig();
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...(options.headers as Record<string, string> | undefined),
  };
  if (accessToken) {
    headers['X-App-Token'] = accessToken;
  }

  let resp: Response;
  try {
    resp = await fetch(`${serverUrl}${path}`, {
      ...options,
      headers,
    });
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    throw new Error(`无法连接后端 (${serverUrl})：请确认 FastAPI 已启动或检查连接设置 [${msg}]`);
  }

  if (resp.status === 401) {
    throw new Error('访问密码 (X-App-Token) 校验失败，请在【连接设置】核对 Access Password');
  }

  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const errBody = await resp.json();
      if (errBody?.detail) {
        detail = typeof errBody.detail === 'string' ? errBody.detail : JSON.stringify(errBody.detail);
      }
    } catch {
      // ignore JSON parse failure
    }
    throw new Error(detail);
  }

  return (await resp.json()) as T;
}

export const api = {
  health: () =>
    request<{ status: string; service: string; version: string; auth_required: boolean }>(
      '/api/health'
    ),

  getSystemStatus: () => request<SystemStatusResponse>('/api/system/status'),

  testPush: (dryRun = false) =>
    request<{
      ok: boolean;
      dry_run: boolean;
      channels_succeeded: string[];
      errors: Record<string, string>;
      markdown_preview: string;
    }>('/api/system/test-push', {
      method: 'POST',
      body: JSON.stringify({ dry_run: dryRun }),
    }),

  syncData: (symbols: string[], refreshUniverse = false) =>
    request<{
      universe_refreshed_count: number;
      synced_symbols: { symbol: string; rows: number }[];
    }>('/api/system/sync', {
      method: 'POST',
      body: JSON.stringify({ symbols, refresh_universe: refreshUniverse }),
    }),

  toggleWatcher: (enable: boolean) =>
    request<SystemStatusResponse['intraday_watcher']>('/api/system/watcher/toggle', {
      method: 'POST',
      body: JSON.stringify({ enable }),
    }),

  getTemplates: () =>
    request<{
      templates: DisciplineTemplate[];
      intraday_guardrails: IntradayGuardrails;
    }>('/api/discipline/templates'),

  getPositions: (poolType: 'HOLDING' | 'WATCHLIST' | 'ALL' = 'ALL', withSnapshot = true) =>
    request<{ count: number; positions: PositionItem[] }>(
      `/api/discipline/positions?pool_type=${poolType}&with_snapshot=${withSnapshot}`
    ),

  upsertPosition: (payload: Record<string, unknown>) =>
    request<{ id: number; position: PositionItem }>('/api/discipline/positions', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  deletePosition: (symbol: string, poolType: 'HOLDING' | 'WATCHLIST') =>
    request<{ deleted: boolean }>(
      `/api/discipline/positions/${encodeURIComponent(symbol)}?pool_type=${poolType}`,
      { method: 'DELETE' }
    ),

  runPatrol: (pushNotify = false, dryRun = true) =>
    request<{
      patrol_date: string;
      title: string;
      markdown_preview: string;
      alerts_to_push: unknown[];
      suppressed_alerts: unknown[];
    }>('/api/discipline/patrol', {
      method: 'POST',
      body: JSON.stringify({
        pool_type: 'ALL',
        push_notify: pushNotify,
        dry_run: dryRun,
      }),
    }),

  runIntradayCheck: (pushNotify = false, dryRun = true) =>
    request<{
      checked_at: string;
      in_trading_session: boolean;
      ma_confirm_unlocked: boolean;
      decision_cards: {
        symbol: string;
        name: string;
        pool_type: string;
        conclusion_tag: string;
        severity: string;
        action_headline: string;
        key_metrics_line: string;
        discipline_anchor: string;
        suppression_reason: string;
      }[];
    }>('/api/discipline/intraday-check', {
      method: 'POST',
      body: JSON.stringify({
        force_outside_hours: true,
        push_notify: pushNotify,
        dry_run: dryRun,
      }),
    }),

  getStrategies: () =>
    request<{ count: number; strategies: StrategyInfo[] }>('/api/market/strategies'),

  getKlineBars: (symbol: string, startDate: string, endDate: string, strategyId?: string) => {
    const q = new URLSearchParams({ start_date: startDate, end_date: endDate, adjust: 'qfq' });
    if (strategyId) q.set('strategy_id', strategyId);
    return request<{ symbol: string; count: number; bars: KlineBar[] }>(
      `/api/market/bars/${encodeURIComponent(symbol)}?${q.toString()}`
    );
  },

  runBacktest: (payload: {
    symbol: string;
    strategy_id: string;
    strategy_params: Record<string, unknown>;
    start_date: string;
    end_date?: string;
    initial_cash: number;
  }) =>
    request<BacktestResponse>('/api/market/backtest', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  screenMarket: (payload: {
    strategy_id: string;
    strategy_params: Record<string, unknown>;
    top_n: number;
    custom_symbols?: string[];
    require_buy_signal: boolean;
    auto_analyze: boolean;
  }) =>
    request<{
      strategy_id: string;
      strategy_name: string;
      count: number;
      candidates: ScreenedCandidateItem[];
    }>('/api/radar/screen', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  analyzeStockRadar: (
    symbol: string,
    payload: {
      name?: string;
      scan_date?: string;
      latest_price?: number;
      pct_chg?: number;
      turnover?: number;
      strategy_reason?: string;
      force_refresh?: boolean;
    }
  ) =>
    request<RadarReportData>(`/api/radar/analyze/${encodeURIComponent(symbol)}`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
};
