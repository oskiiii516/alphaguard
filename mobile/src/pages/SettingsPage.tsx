import React, { useEffect, useState } from 'react';
import {
  BellRing,
  CheckCircle2,
  Database,
  Eye,
  EyeOff,
  Power,
  RefreshCw,
  Save,
  Server,
  Wifi,
} from 'lucide-react';
import { api, getConnectionConfig, saveConnectionConfig } from '../lib/apiClient';
import type { SystemStatusResponse } from '../types/api';

interface SettingsPageProps {
  onConnectionChanged?: () => void;
}

export const SettingsPage: React.FC<SettingsPageProps> = ({ onConnectionChanged }) => {
  const initial = getConnectionConfig();
  const [serverUrl, setServerUrl] = useState(initial.serverUrl);
  const [accessToken, setAccessToken] = useState(initial.accessToken);
  const [showPassword, setShowPassword] = useState(false);

  const [status, setStatus] = useState<SystemStatusResponse | null>(null);
  const [testingConn, setTestingConn] = useState(false);
  const [testingPush, setTestingPush] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [feedback, setFeedback] = useState<{ type: 'ok' | 'err'; text: string } | null>(null);
  const [pushPreview, setPushPreview] = useState('');

  const fetchStatus = async () => {
    try {
      const st = await api.getSystemStatus();
      setStatus(st);
    } catch {
      // silent on mount if server not yet configured
    }
  };

  useEffect(() => {
    void fetchStatus();
  }, []);

  const handleSaveAndTest = async (e: React.FormEvent) => {
    e.preventDefault();
    const saved = saveConnectionConfig(serverUrl, accessToken);
    setServerUrl(saved.serverUrl);
    setAccessToken(saved.accessToken);
    setTestingConn(true);
    setFeedback(null);
    try {
      const health = await api.health();
      const sys = await api.getSystemStatus();
      setStatus(sys);
      onConnectionChanged?.();
      setFeedback({
        type: 'ok',
        text: `连接成功 (${health.service} v${health.version}) · ${
          health.auth_required ? '已通过 X-App-Token 密码鉴权' : '当前为本地免密模式'
        }`,
      });
    } catch (err) {
      setFeedback({
        type: 'err',
        text: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setTestingConn(false);
    }
  };

  const handleTestPush = async () => {
    setTestingPush(true);
    setFeedback(null);
    try {
      const res = await api.testPush(false);
      setPushPreview(res.markdown_preview);
      if (res.dry_run) {
        setFeedback({
          type: 'ok',
          text: '后端暂未配置 Webhook URL，已自动返回 Dry-Run 手机推送排版预览',
        });
      } else if (res.ok) {
        setFeedback({
          type: 'ok',
          text: `手机推送发送成功！已送达通道：${res.channels_succeeded.join(', ')}`,
        });
      } else {
        setFeedback({
          type: 'err',
          text: `部分推送通道异常：${JSON.stringify(res.errors)}`,
        });
      }
    } catch (err) {
      setFeedback({
        type: 'err',
        text: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setTestingPush(false);
    }
  };

  const handleToggleWatcher = async () => {
    if (!status) return;
    try {
      const next = !status.intraday_watcher.running;
      await api.toggleWatcher(next);
      await fetchStatus();
      setFeedback({
        type: 'ok',
        text: next ? '已开启盘中哨兵 3 分钟自动巡检' : '已暂停盘中哨兵后台巡检',
      });
    } catch (err) {
      setFeedback({
        type: 'err',
        text: err instanceof Error ? err.message : String(err),
      });
    }
  };

  const handleSyncCache = async () => {
    setSyncing(true);
    setFeedback(null);
    try {
      const res = await api.syncData(['600519', '300750', '600036'], true);
      await fetchStatus();
      setFeedback({
        type: 'ok',
        text: `增量同步完成：已刷新全市场股票池 ${res.universe_refreshed_count} 只，更新核心标的 ${res.synced_symbols.length} 只`,
      });
    } catch (err) {
      setFeedback({
        type: 'err',
        text: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setSyncing(false);
    }
  };

  return (
    <div className="space-y-4 pb-6">
      {/* Dynamic Backend Connection Config (Persisted in localStorage, Zero APK Rebuild Needed) */}
      <form
        onSubmit={handleSaveAndTest}
        className="rounded-2xl border border-ag-border bg-ag-panel p-4 space-y-3.5"
      >
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-bold text-white flex items-center gap-1.5">
            <Server className="w-4 h-4 text-ag-accent" />
            后端服务连接配置
          </h2>
          <span className="text-[11px] text-ag-muted">本地持久化 · 换服务器免重打包</span>
        </div>

        <div className="space-y-1 text-xs">
          <label className="block text-ag-muted">
            Server URL（本地联调 / 局域网 IP / 云服务器 HTTPS 地址）
          </label>
          <input
            required
            value={serverUrl}
            onChange={(e) => setServerUrl(e.target.value)}
            placeholder="http://127.0.0.1:8000 或 http://192.168.1.x:8000"
            className="w-full h-11 rounded-xl bg-ag-elevated border border-ag-border px-3 text-white font-mono text-xs"
          />
        </div>

        <div className="space-y-1 text-xs">
          <label className="block text-ag-muted">
            Access Password（对应后端 .env 中的 APP_API_TOKEN / APP_PASSWORD）
          </label>
          <div className="relative">
            <input
              type={showPassword ? 'text' : 'password'}
              value={accessToken}
              onChange={(e) => setAccessToken(e.target.value)}
              placeholder="后端未设密码则留空"
              className="w-full h-11 rounded-xl bg-ag-elevated border border-ag-border pl-3 pr-10 text-white font-mono text-xs"
            />
            <button
              type="button"
              onClick={() => setShowPassword((v) => !v)}
              className="absolute right-2.5 top-1/2 -translate-y-1/2 p-1 text-ag-muted hover:text-white"
            >
              {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
            </button>
          </div>
        </div>

        <div className="grid grid-cols-2 gap-2.5 pt-1">
          <button
            type="submit"
            disabled={testingConn}
            className="min-h-[44px] rounded-xl bg-ag-accent hover:bg-blue-500 text-white font-semibold text-xs flex items-center justify-center gap-1.5 transition disabled:opacity-50"
          >
            {testingConn ? (
              <RefreshCw className="w-4 h-4 animate-spin" />
            ) : (
              <Save className="w-4 h-4" />
            )}
            保存并测试连接
          </button>

          <button
            type="button"
            disabled={testingPush}
            onClick={handleTestPush}
            className="min-h-[44px] rounded-xl bg-ag-elevated border border-ag-border text-ag-text hover:border-ag-accent font-semibold text-xs flex items-center justify-center gap-1.5 transition disabled:opacity-50"
          >
            <BellRing className="w-4 h-4 text-ag-warn" />
            {testingPush ? '发送测试中...' : '测试手机推送'}
          </button>
        </div>
      </form>

      {feedback && (
        <div
          className={`rounded-xl border px-3.5 py-2.5 text-xs flex items-start gap-2 ${
            feedback.type === 'ok'
              ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-200'
              : 'border-ag-up/50 bg-ag-up/10 text-red-200'
          }`}
        >
          <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5" />
          <span>{feedback.text}</span>
        </div>
      )}

      {pushPreview && (
        <section className="rounded-2xl border border-ag-border bg-ag-panel p-3.5 space-y-2">
          <div className="text-xs font-semibold text-ag-muted">手机推送 Markdown 预览</div>
          <pre className="text-[11px] text-ag-text whitespace-pre-wrap bg-ag-elevated rounded-xl p-3 border border-ag-border overflow-x-auto">
            {pushPreview}
          </pre>
        </section>
      )}

      {/* System Runtime & SQLite Cache Telemetry */}
      {status && (
        <section className="rounded-2xl border border-ag-border bg-ag-panel p-4 space-y-3 text-xs">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-bold text-white flex items-center gap-1.5">
              <Database className="w-4 h-4 text-sky-400" />
              后端引擎与本地缓存状态
            </h3>
            <span className="inline-flex items-center gap-1 text-[11px] text-emerald-400">
              <Wifi className="w-3.5 h-3.5" />
              在线
            </span>
          </div>

          <div className="grid grid-cols-2 gap-2.5 num-tabular">
            <div className="rounded-xl bg-ag-elevated border border-ag-border p-3">
              <div className="text-ag-muted text-[11px]">已缓存股票 / 总日K线</div>
              <div className="mt-1 text-sm font-bold text-white">
                {status.cache.cached_symbols} 只 / {status.cache.total_bars} 根
              </div>
              <div className="text-[10px] text-ag-muted mt-0.5">
                最新K线: {status.cache.latest_bar_date}
              </div>
            </div>

            <div className="rounded-xl bg-ag-elevated border border-ag-border p-3">
              <div className="text-ag-muted text-[11px]">AI 排雷引擎 & 缓存</div>
              <div className="mt-1 text-sm font-bold text-white">
                {status.llm.configured ? status.llm.model_name : '规则排雷兜底'}
              </div>
              <div className="text-[10px] text-ag-muted mt-0.5">
                累计排雷简报: {status.cache.ai_radar_reports} 份
              </div>
            </div>
          </div>

          <div className="rounded-xl bg-ag-elevated border border-ag-border p-3 flex items-center justify-between">
            <div>
              <div className="font-semibold text-white">上班族盘中哨兵 (3分钟轮询)</div>
              <div className="text-[11px] text-ag-muted mt-0.5">
                状态：{status.intraday_watcher.running ? '后台运行中' : '未启动'} ·{' '}
                {status.intraday_watcher.in_trading_session ? '当前处于交易时段' : '当前休市静默'}
              </div>
            </div>
            <button
              type="button"
              onClick={handleToggleWatcher}
              className={`min-h-[38px] px-3 rounded-xl text-xs font-semibold flex items-center gap-1.5 border transition ${
                status.intraday_watcher.running
                  ? 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40'
                  : 'bg-ag-panel text-ag-muted border-ag-border hover:text-white'
              }`}
            >
              <Power className="w-3.5 h-3.5" />
              {status.intraday_watcher.running ? '运行中' : '开启哨兵'}
            </button>
          </div>

          <div className="flex items-center justify-between text-[11px] text-ag-muted pt-1">
            <span>
              已启用推送通道：
              {status.push_channels.length > 0
                ? status.push_channels.join(', ')
                : '未配置 Webhook (默认 Dry-Run)'}
            </span>
          </div>

          <button
            type="button"
            disabled={syncing}
            onClick={handleSyncCache}
            className="w-full min-h-[42px] rounded-xl bg-ag-elevated border border-ag-border hover:border-ag-accent text-ag-text font-medium text-xs flex items-center justify-center gap-1.5 transition disabled:opacity-50"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${syncing ? 'animate-spin' : ''}`} />
            {syncing ? '正在增量更新全市场快照与K线...' : '手动触发全市场快照 & 增量K线更新'}
          </button>
        </section>
      )}
    </div>
  );
};
