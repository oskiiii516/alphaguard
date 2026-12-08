import React, { useEffect, useState } from 'react';
import {
  AlertOctagon,
  AlertTriangle,
  BookmarkPlus,
  Check,
  LineChart,
  Radar,
  Search,
  ShieldCheck,
  Sparkles,
} from 'lucide-react';
import { api } from '../lib/apiClient';
import type { RadarReportData, ScreenedCandidateItem, StrategyInfo } from '../types/api';

interface RadarPageProps {
  onJumpToChart?: (symbol: string) => void;
}

export const RadarPage: React.FC<RadarPageProps> = ({ onJumpToChart }) => {
  const [strategies, setStrategies] = useState<StrategyInfo[]>([]);
  const [selectedStrategyId, setSelectedStrategyId] = useState('ma_trend');
  const [topN, setTopN] = useState(5);
  const [customPoolInput, setCustomPoolInput] = useState('');
  const [autoAnalyze, setAutoAnalyze] = useState(true);

  const [candidates, setCandidates] = useState<ScreenedCandidateItem[]>([]);
  const [screening, setScreening] = useState(false);
  const [analyzingMap, setAnalyzingMap] = useState<Record<string, boolean>>({});
  const [addedWatchMap, setAddedWatchMap] = useState<Record<string, boolean>>({});
  const [error, setError] = useState('');

  // Quick single-stock AI radar lookup
  const [quickSymbol, setQuickSymbol] = useState('');
  const [quickLoading, setQuickLoading] = useState(false);

  useEffect(() => {
    api
      .getStrategies()
      .then((res) => {
        setStrategies(res.strategies);
        if (res.strategies.length > 0) {
          setSelectedStrategyId(res.strategies[0].strategy_id);
        }
      })
      .catch((err) => setError(err instanceof Error ? err.message : String(err)));
  }, []);

  const handleScreen = async () => {
    setScreening(true);
    setError('');
    try {
      const customList = customPoolInput
        .split(/[\s,，;；]+/)
        .map((s) => s.trim())
        .filter((s) => s.length >= 6);

      const res = await api.screenMarket({
        strategy_id: selectedStrategyId,
        strategy_params: {},
        top_n: topN,
        custom_symbols: customList.length > 0 ? customList : undefined,
        require_buy_signal: customList.length === 0,
        auto_analyze: autoAnalyze,
      });

      if (res.candidates.length === 0 && customList.length === 0) {
        // Fallback to top score ranking if zero strict buy signals today
        const fb = await api.screenMarket({
          strategy_id: selectedStrategyId,
          strategy_params: {},
          top_n: topN,
          require_buy_signal: false,
          auto_analyze: autoAnalyze,
        });
        setCandidates(fb.candidates);
      } else {
        setCandidates(res.candidates);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setScreening(false);
    }
  };

  const handleAnalyzeOne = async (cand: ScreenedCandidateItem, forceRefresh = false) => {
    setAnalyzingMap((prev) => ({ ...prev, [cand.symbol]: true }));
    setError('');
    try {
      const rep = await api.analyzeStockRadar(cand.symbol, {
        name: cand.name,
        scan_date: cand.date,
        latest_price: cand.close,
        pct_chg: cand.pct_chg,
        turnover: cand.turnover,
        strategy_reason: cand.signal_reason,
        force_refresh: forceRefresh,
      });
      setCandidates((prev) =>
        prev.map((item) => (item.symbol === cand.symbol ? { ...item, radar: rep } : item))
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setAnalyzingMap((prev) => ({ ...prev, [cand.symbol]: false }));
    }
  };

  const handleQuickRadar = async (e: React.FormEvent) => {
    e.preventDefault();
    const code = quickSymbol.trim();
    if (!code) return;
    setQuickLoading(true);
    setError('');
    try {
      const rep = await api.analyzeStockRadar(code, { force_refresh: false });
      const newEntry: ScreenedCandidateItem = {
        symbol: rep.symbol || code,
        name: rep.name || code,
        date: rep.scan_date || new Date().toISOString().slice(0, 10),
        close: 0,
        pct_chg: 0,
        amount: 0,
        turnover: 0,
        signal: 0,
        score: 0,
        signal_reason: '手动指定单股排雷诊断',
        radar: rep,
      };
      setCandidates((prev) => [
        newEntry,
        ...prev.filter((item) => item.symbol !== newEntry.symbol),
      ]);
      setQuickSymbol('');
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setQuickLoading(false);
    }
  };

  const handleAddToWatchlist = async (cand: ScreenedCandidateItem) => {
    try {
      const suggestion = cand.radar?.catalyst_summary
        ? `初筛信号：${cand.signal_reason} | 排雷摘要：${cand.radar.catalyst_summary.slice(0, 60)}`
        : `初筛入选：${cand.signal_reason}`;
      await api.upsertPosition({
        symbol: cand.symbol,
        name: cand.name,
        pool_type: 'WATCHLIST',
        template_id: 'trend_pullback',
        buy_logic: suggestion,
      });
      setAddedWatchMap((prev) => ({ ...prev, [cand.symbol]: true }));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const renderRiskBadge = (radar?: RadarReportData) => {
    if (!radar) return null;
    if (radar.risk_level === 'HIGH') {
      return (
        <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-xs font-bold bg-ag-up/20 text-ag-up border border-ag-up/50">
          <AlertOctagon className="w-3.5 h-3.5" />
          红灯高危 · HIGH
        </span>
      );
    }
    if (radar.risk_level === 'MEDIUM') {
      return (
        <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-xs font-bold bg-ag-warn/20 text-ag-warn border border-ag-warn/50">
          <AlertTriangle className="w-3.5 h-3.5" />
          黄灯设防 · MEDIUM
        </span>
      );
    }
    return (
      <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-xs font-bold bg-emerald-500/20 text-emerald-300 border border-emerald-500/40">
        <ShieldCheck className="w-3.5 h-3.5" />
        绿灯稳健 · LOW
      </span>
    );
  };

  return (
    <div className="space-y-4 pb-6">
      {/* Stage 1 Screener Controls */}
      <section className="rounded-2xl border border-ag-border bg-ag-panel p-4 space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-bold text-white flex items-center gap-1.5">
            <Radar className="w-4 h-4 text-ag-accent" />
            硬指标漏斗初筛 + AI 舆情排雷
          </h2>
          <span className="text-[11px] text-ag-muted">自动剔除 ST/退市/低成交额</span>
        </div>

        <div className="grid grid-cols-3 gap-2.5 text-xs">
          <div className="col-span-2">
            <label className="block text-ag-muted mb-1">初筛量化策略</label>
            <select
              value={selectedStrategyId}
              onChange={(e) => setSelectedStrategyId(e.target.value)}
              className="w-full h-10 rounded-xl bg-ag-elevated border border-ag-border px-3 text-white"
            >
              {strategies.map((s) => (
                <option key={s.strategy_id} value={s.strategy_id}>
                  {s.name}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="block text-ag-muted mb-1">候选 Top N</label>
            <select
              value={topN}
              onChange={(e) => setTopN(Number(e.target.value))}
              className="w-full h-10 rounded-xl bg-ag-elevated border border-ag-border px-2.5 text-white num-tabular"
            >
              <option value={3}>Top 3</option>
              <option value={5}>Top 5</option>
              <option value={8}>Top 8</option>
              <option value={10}>Top 10</option>
            </select>
          </div>
        </div>

        <div className="text-xs">
          <label className="block text-ag-muted mb-1">
            限定扫描股票池（留空默认扫描全市场活跃股，或输入代码空格分隔）
          </label>
          <input
            placeholder="留空=全市场活跃池；例如 300394 688041 600519"
            value={customPoolInput}
            onChange={(e) => setCustomPoolInput(e.target.value)}
            className="w-full h-10 rounded-xl bg-ag-elevated border border-ag-border px-3 text-white num-tabular"
          />
        </div>

        <label className="flex items-center gap-2 text-xs text-ag-muted cursor-pointer select-none">
          <input
            type="checkbox"
            checked={autoAnalyze}
            onChange={(e) => setAutoAnalyze(e.target.checked)}
            className="rounded border-ag-border bg-ag-elevated text-ag-accent"
          />
          初筛完成后自动抓取近7天巨潮公告/新闻并生成 AI 排雷灯
        </label>

        <button
          type="button"
          disabled={screening}
          onClick={handleScreen}
          className="w-full min-h-[44px] rounded-xl bg-ag-accent hover:bg-blue-500 active:scale-[0.99] text-white font-semibold text-xs flex items-center justify-center gap-2 transition disabled:opacity-50"
        >
          <Sparkles className="w-4 h-4" />
          {screening ? '正在执行量价初筛与排雷扫描...' : '一键启动市场初筛 & AI 排雷'}
        </button>
      </section>

      {/* Quick Single-Stock Radar Input */}
      <form
        onSubmit={handleQuickRadar}
        className="rounded-2xl border border-ag-border bg-ag-panel p-3 flex items-center gap-2"
      >
        <Search className="w-4 h-4 text-ag-muted ml-1 shrink-0" />
        <input
          placeholder="输入单只股票代码快速排雷 (如 300750)"
          value={quickSymbol}
          onChange={(e) => setQuickSymbol(e.target.value)}
          className="flex-1 bg-transparent text-xs text-white focus:outline-none num-tabular"
        />
        <button
          type="submit"
          disabled={quickLoading || !quickSymbol.trim()}
          className="min-h-[36px] px-3.5 rounded-xl bg-ag-elevated border border-ag-border text-xs font-semibold text-ag-text hover:border-ag-accent disabled:opacity-40"
        >
          {quickLoading ? '排雷中...' : '单股排雷'}
        </button>
      </form>

      {error && (
        <div className="rounded-xl border border-ag-up/50 bg-ag-up/10 px-3.5 py-2.5 text-xs text-red-200">
          {error}
        </div>
      )}

      {/* Candidate & Risk Light Cards */}
      {candidates.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-ag-border bg-ag-panel/40 py-10 px-4 text-center space-y-1.5">
          <Radar className="w-8 h-8 text-ag-muted mx-auto" />
          <p className="text-sm font-medium text-ag-text">等待启动市场扫描或单股排雷</p>
          <p className="text-xs text-ag-muted">
            结合巨潮法定公告、东财新闻与最新季报财务摘要识别潜在雷区
          </p>
        </div>
      ) : (
        <div className="space-y-3">
          {candidates.map((cand) => {
            const rep = cand.radar;
            const isAnalyzing = Boolean(analyzingMap[cand.symbol]);
            const isAdded = Boolean(addedWatchMap[cand.symbol]);

            return (
              <article
                key={cand.symbol}
                className="rounded-2xl border border-ag-border bg-ag-panel p-4 space-y-3"
              >
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <div className="flex items-center gap-2">
                      <h3 className="text-base font-bold text-white">
                        {cand.name || cand.symbol}
                      </h3>
                      <span className="text-xs text-ag-muted num-tabular">{cand.symbol}</span>
                    </div>
                    <p className="text-[11px] text-sky-400 mt-0.5">{cand.signal_reason}</p>
                  </div>

                  {cand.close > 0 ? (
                    <div className="text-right num-tabular">
                      <div
                        className={`text-base font-bold ${
                          cand.pct_chg >= 0 ? 'text-ag-up' : 'text-ag-down'
                        }`}
                      >
                        {cand.close.toFixed(2)}
                        <span className="ml-1.5 text-xs">
                          {cand.pct_chg >= 0 ? '+' : ''}
                          {cand.pct_chg.toFixed(2)}%
                        </span>
                      </div>
                      <div className="text-[11px] text-ag-muted">
                        成交 {(cand.amount / 1e8).toFixed(2)}亿 · 得分 {cand.score.toFixed(1)}
                      </div>
                    </div>
                  ) : (
                    <span className="text-[11px] text-ag-muted num-tabular">{cand.date}</span>
                  )}
                </div>

                {/* AI Risk Light Block */}
                {rep ? (
                  <div className="rounded-xl bg-ag-elevated border border-ag-border p-3 space-y-2 text-xs">
                    <div className="flex items-center justify-between gap-2 flex-wrap">
                      {renderRiskBadge(rep)}
                      <span className="text-[10px] text-ag-muted">
                        {rep.cache_hit ? '命中本地缓存' : '实时解析'} · {rep.model_name}
                      </span>
                    </div>

                    <div className="flex flex-wrap gap-1.5 pt-0.5">
                      {rep.risk_flags.map((flag) => (
                        <span
                          key={flag}
                          className={`text-[11px] px-2 py-0.5 rounded-md border ${
                            rep.risk_level === 'HIGH'
                              ? 'bg-ag-up/15 border-ag-up/40 text-red-200'
                              : rep.risk_level === 'MEDIUM'
                              ? 'bg-ag-warn/15 border-ag-warn/40 text-amber-200'
                              : 'bg-emerald-500/10 border-emerald-500/30 text-emerald-200'
                          }`}
                        >
                          {flag}
                        </span>
                      ))}
                    </div>

                    <p className="text-ag-text leading-relaxed">
                      <strong className="text-white">核心催化：</strong>
                      {rep.catalyst_summary}
                    </p>
                    <p className="text-ag-muted leading-relaxed">
                      <strong className="text-ag-text">纪律观察：</strong>
                      {rep.discipline_suggestion}
                    </p>
                  </div>
                ) : (
                  <button
                    type="button"
                    disabled={isAnalyzing}
                    onClick={() => handleAnalyzeOne(cand)}
                    className="w-full min-h-[38px] rounded-xl bg-ag-elevated border border-ag-border text-xs font-medium text-sky-400 hover:border-ag-accent transition"
                  >
                    {isAnalyzing ? '正在抓取近7天公告新闻排雷...' : '点击运行 AI 舆情与财报排雷'}
                  </button>
                )}

                {/* Card Footer Actions */}
                <div className="grid grid-cols-2 gap-2 pt-0.5">
                  <button
                    type="button"
                    disabled={isAdded}
                    onClick={() => handleAddToWatchlist(cand)}
                    className="min-h-[40px] rounded-xl bg-ag-elevated border border-ag-border text-xs font-semibold text-ag-text hover:border-ag-accent flex items-center justify-center gap-1.5 transition disabled:opacity-60"
                  >
                    {isAdded ? (
                      <>
                        <Check className="w-3.5 h-3.5 text-emerald-400" />
                        已入观察池
                      </>
                    ) : (
                      <>
                        <BookmarkPlus className="w-3.5 h-3.5 text-ag-accent" />
                        一键加入观察池
                      </>
                    )}
                  </button>

                  <button
                    type="button"
                    onClick={() => onJumpToChart?.(cand.symbol)}
                    className="min-h-[40px] rounded-xl bg-ag-elevated border border-ag-border text-xs font-medium text-ag-muted hover:text-white flex items-center justify-center gap-1.5 transition"
                  >
                    <LineChart className="w-3.5 h-3.5" />
                    K线复盘回测
                  </button>
                </div>
              </article>
            );
          })}
        </div>
      )}
    </div>
  );
};
