import React, { useCallback, useEffect, useState } from 'react';
import { CandlestickChart, Radar, Settings, ShieldCheck } from 'lucide-react';
import { api, getConnectionConfig } from './lib/apiClient';
import { ChartPage } from './pages/ChartPage';
import { DisciplinePage } from './pages/DisciplinePage';
import { RadarPage } from './pages/RadarPage';
import { SettingsPage } from './pages/SettingsPage';

type TabKey = 'discipline' | 'radar' | 'chart' | 'settings';

export const App: React.FC = () => {
  const [activeTab, setActiveTab] = useState<TabKey>('discipline');
  const [chartSymbol, setChartSymbol] = useState<string>('600519');
  const [online, setOnline] = useState<boolean | null>(null);
  const [serverHost, setServerHost] = useState<string>(() => getConnectionConfig().serverUrl);

  const checkHealth = useCallback(async () => {
    setServerHost(getConnectionConfig().serverUrl);
    try {
      await api.health();
      setOnline(true);
    } catch {
      setOnline(false);
    }
  }, []);

  useEffect(() => {
    void checkHealth();
    const handler = () => void checkHealth();
    window.addEventListener('alphaguard-config-changed', handler);
    return () => window.removeEventListener('alphaguard-config-changed', handler);
  }, [checkHealth]);

  const handleJumpToChart = (symbol: string) => {
    setChartSymbol(symbol);
    setActiveTab('chart');
  };

  return (
    <div className="min-h-screen bg-ag-bg text-ag-text flex flex-col max-w-lg mx-auto border-x border-ag-border/40">
      {/* Top Safe-Area Header */}
      <header className="sticky top-0 z-30 safe-pt pb-2.5 px-4 bg-ag-bg/95 backdrop-blur border-b border-ag-border flex items-center justify-between">
        <div className="flex items-center gap-2">
          <div className="w-7 h-7 rounded-lg bg-ag-accent/20 border border-ag-accent/50 flex items-center justify-center text-ag-accent font-bold text-sm">
            α
          </div>
          <div>
            <h1 className="text-sm font-bold text-white tracking-tight leading-none">
              AlphaGuard
            </h1>
            <p className="text-[10px] text-ag-muted mt-0.5">A股纪律风控与AI排雷工作台</p>
          </div>
        </div>

        <button
          type="button"
          onClick={() => setActiveTab('settings')}
          className="px-2.5 py-1 rounded-full bg-ag-panel border border-ag-border text-[11px] flex items-center gap-1.5"
        >
          <span
            className={`w-2 h-2 rounded-full ${
              online === true
                ? 'bg-emerald-400'
                : online === false
                ? 'bg-ag-up'
                : 'bg-ag-warn'
            }`}
          />
          <span className="text-ag-muted truncate max-w-[130px]">
            {online === true ? '后端已连' : online === false ? '未连接·点此配置' : '连接检测中'}
          </span>
        </button>
      </header>

      {/* Main Scrollable Viewport */}
      <main className="flex-1 px-3.5 pt-3.5 pb-24 overflow-x-hidden">
        {online === false && activeTab !== 'settings' && (
          <div className="mb-3 rounded-xl border border-ag-warn/40 bg-ag-warn/10 px-3 py-2 text-xs text-amber-200 flex items-center justify-between gap-2">
            <span>未连通 {serverHost}，请确认 FastAPI 已启动</span>
            <button
              type="button"
              onClick={() => setActiveTab('settings')}
              className="shrink-0 underline font-semibold text-white"
            >
              去设置
            </button>
          </div>
        )}

        {activeTab === 'discipline' && <DisciplinePage />}
        {activeTab === 'radar' && <RadarPage onJumpToChart={handleJumpToChart} />}
        {activeTab === 'chart' && <ChartPage initialSymbol={chartSymbol} />}
        {activeTab === 'settings' && <SettingsPage onConnectionChanged={checkHealth} />}
      </main>

      {/* Fixed Bottom 4-Tab Thumb Navigation Bar */}
      <nav className="fixed bottom-0 left-0 right-0 z-40 bg-ag-panel/95 backdrop-blur border-t border-ag-border safe-pb-nav">
        <div className="max-w-lg mx-auto grid grid-cols-4 px-2 pt-1.5">
          <button
            type="button"
            onClick={() => setActiveTab('discipline')}
            className={`min-h-[48px] flex flex-col items-center justify-center gap-0.5 rounded-xl transition ${
              activeTab === 'discipline' ? 'text-ag-accent font-semibold' : 'text-ag-muted'
            }`}
          >
            <ShieldCheck className="w-5 h-5" />
            <span className="text-[11px]">纪律执行官</span>
          </button>

          <button
            type="button"
            onClick={() => setActiveTab('radar')}
            className={`min-h-[48px] flex flex-col items-center justify-center gap-0.5 rounded-xl transition ${
              activeTab === 'radar' ? 'text-ag-accent font-semibold' : 'text-ag-muted'
            }`}
          >
            <Radar className="w-5 h-5" />
            <span className="text-[11px]">初筛排雷</span>
          </button>

          <button
            type="button"
            onClick={() => setActiveTab('chart')}
            className={`min-h-[48px] flex flex-col items-center justify-center gap-0.5 rounded-xl transition ${
              activeTab === 'chart' ? 'text-ag-accent font-semibold' : 'text-ag-muted'
            }`}
          >
            <CandlestickChart className="w-5 h-5" />
            <span className="text-[11px]">K线回测</span>
          </button>

          <button
            type="button"
            onClick={() => setActiveTab('settings')}
            className={`min-h-[48px] flex flex-col items-center justify-center gap-0.5 rounded-xl transition ${
              activeTab === 'settings' ? 'text-ag-accent font-semibold' : 'text-ag-muted'
            }`}
          >
            <Settings className="w-5 h-5" />
            <span className="text-[11px]">连接设置</span>
          </button>
        </div>
      </nav>
    </div>
  );
};

export default App;
