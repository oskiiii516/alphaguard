import React, { useCallback, useEffect, useState } from 'react';
import { Play, RefreshCw, SlidersHorizontal } from 'lucide-react';
import { KlineChart } from '../components/KlineChart';
import { api } from '../lib/apiClient';
import type { BacktestResponse, KlineBar, StrategyInfo } from '../types/api';

interface ChartPageProps {
  initialSymbol?: string;
}

export const ChartPage: React.FC<ChartPageProps> = ({ initialSymbol = '600519' }) => {
  const [symbol, setSymbol] = useState(initialSymbol);
  const [startDate, setStartDate] = useState('2026-01-01');
  const [strategies, setStrategies] = useState<StrategyInfo[]>([]);
  const [selectedStrategyId, setSelectedStrategyId] = useState('ma_trend');
  const [strategyParams, setStrategyParams] = useState<Record<string, number | boolean | string>>(
    {}
  );
  const [showParams, setShowParams] = useState(false);

  const [bars, setBars] = useState<KlineBar[]>([]);
  const [btResult, setBtResult] = useState<BacktestResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (initialSymbol) {
      setSymbol(initialSymbol);
    }
  }, [initialSymbol]);

  useEffect(() => {
    api
      .getStrategies()
      .then((res) => {
        setStrategies(res.strategies);
        if (res.strategies.length > 0) {
          const first = res.strategies[0];
          setSelectedStrategyId(first.strategy_id);
          const defaults: Record<string, number | boolean | string> = {};
          for (const p of first.params_schema) {
            defaults[p.name] = p.default;
          }
          setStrategyParams(defaults);
        }
      })
      .catch((err) => setError(err instanceof Error ? err.message : String(err)));
  }, []);

  const handleStrategyChange = (newId: string) => {
    setSelectedStrategyId(newId);
    const found = strategies.find((s) => s.strategy_id === newId);
    if (found) {
      const defaults: Record<string, number | boolean | string> = {};
      for (const p of found.params_schema) {
        defaults[p.name] = p.default;
      }
      setStrategyParams(defaults);
    }
  };

  const runChartAndBacktest = useCallback(async () => {
    if (!symbol.trim()) return;
    setLoading(true);
    setError('');
    try {
      const res = await api.runBacktest({
        symbol: symbol.trim(),
        strategy_id: selectedStrategyId,
        strategy_params: strategyParams,
        start_date: startDate,
        initial_cash: 200000,
      });
      setBtResult(res);
      setBars(res.signals_bars);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [symbol, selectedStrategyId, strategyParams, startDate]);

  useEffect(() => {
    if (strategies.length > 0) {
      void runChartAndBacktest();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [strategies.length, initialSymbol]);

  const currentStrategy = strategies.find((s) => s.strategy_id === selectedStrategyId);
  const m = btResult?.metrics;

  return (
    <div className="space-y-4 pb-6">
      {/* Symbol & Strategy Control Panel */}
      <section className="rounded-2xl border border-ag-border bg-ag-panel p-4 space-y-3">
        <div className="grid grid-cols-5 gap-2 text-xs">
          <div className="col-span-2">
            <label className="block text-ag-muted mb-1">股票代码</label>
            <input
              value={symbol}
              onChange={(e) => setSymbol(e.target.value)}
              placeholder="如 600519"
              className="w-full h-10 rounded-xl bg-ag-elevated border border-ag-border px-3 text-white font-semibold num-tabular"
            />
          </div>
          <div className="col-span-3">
            <label className="block text-ag-muted mb-1">起始日期</label>
            <input
              type="date"
              value={startDate}
              onChange={(e) => setStartDate(e.target.value)}
              className="w-full h-10 rounded-xl bg-ag-elevated border border-ag-border px-3 text-white num-tabular"
            />
          </div>
        </div>

        <div className="flex items-end gap-2 text-xs">
          <div className="flex-1">
            <label className="block text-ag-muted mb-1">回测策略插件</label>
            <select
              value={selectedStrategyId}
              onChange={(e) => handleStrategyChange(e.target.value)}
              className="w-full h-10 rounded-xl bg-ag-elevated border border-ag-border px-3 text-white"
            >
              {strategies.map((s) => (
                <option key={s.strategy_id} value={s.strategy_id}>
                  {s.name}
                </option>
              ))}
            </select>
          </div>
          <button
            type="button"
            onClick={() => setShowParams((v) => !v)}
            className="h-10 px-3 rounded-xl bg-ag-elevated border border-ag-border text-ag-muted hover:text-white flex items-center gap-1"
          >
            <SlidersHorizontal className="w-3.5 h-3.5" />
            调参
          </button>
        </div>

        {/* Dynamic Auto-Rendered Strategy Parameter Controls */}
        {showParams && currentStrategy && (
          <div className="rounded-xl bg-ag-elevated/80 border border-ag-border p-3 grid grid-cols-2 gap-2.5 text-xs">
            {currentStrategy.params_schema.map((spec) => (
              <div key={spec.name}>
                <label className="block text-ag-muted mb-1">{spec.label}</label>
                <input
                  type="number"
                  min={spec.min ?? undefined}
                  max={spec.max ?? undefined}
                  step={spec.step ?? 1}
                  value={Number(strategyParams[spec.name] ?? spec.default)}
                  onChange={(e) =>
                    setStrategyParams((prev) => ({
                      ...prev,
                      [spec.name]:
                        spec.type === 'int'
                          ? parseInt(e.target.value || '0', 10)
                          : parseFloat(e.target.value || '0'),
                    }))
                  }
                  className="w-full h-9 rounded-lg bg-ag-panel border border-ag-border px-2.5 text-white num-tabular"
                />
              </div>
            ))}
          </div>
        )}

        <button
          type="button"
          disabled={loading}
          onClick={runChartAndBacktest}
          className="w-full min-h-[44px] rounded-xl bg-ag-accent hover:bg-blue-500 active:scale-[0.99] text-white font-semibold text-xs flex items-center justify-center gap-1.5 transition disabled:opacity-50"
        >
          {loading ? (
            <>
              <RefreshCw className="w-4 h-4 animate-spin" />
              正在加载 K 线与 A 股真实回测...
            </>
          ) : (
            <>
              <Play className="w-4 h-4" />
              加载交互式 K 线 & 运行 A 股回测 (T+1/佣金/印花税)
            </>
          )}
        </button>
      </section>

      {error && (
        <div className="rounded-xl border border-ag-up/50 bg-ag-up/10 px-3.5 py-2.5 text-xs text-red-200">
          {error}
        </div>
      )}

      {/* Gesture-Scalable Lightweight Chart */}
      {bars.length > 0 && (
        <section className="space-y-1.5">
          <div className="flex items-center justify-between px-1 text-[11px] text-ag-muted">
            <span>前复权日K · 支持单指拖动与双指捏合缩放</span>
            <span className="num-tabular">共 {bars.length} 根K线</span>
          </div>
          <KlineChart bars={bars} trades={btResult?.trades ?? []} height={340} />
        </section>
      )}

      {/* A-Share Backtest Performance Summary Grid */}
      {m && (
        <section className="rounded-2xl border border-ag-border bg-ag-panel p-4 space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-bold text-white">A 股原生回测绩效</h3>
            <span className="text-[11px] text-ag-muted num-tabular">
              初始 20万 → 期末 {m.final_equity.toLocaleString('zh-CN')} 元
            </span>
          </div>

          <div className="grid grid-cols-2 gap-2.5 num-tabular">
            <div className="rounded-xl bg-ag-elevated border border-ag-border p-3">
              <div className="text-[11px] text-ag-muted">策略总收益率 / 年化</div>
              <div
                className={`mt-1 text-lg font-bold ${
                  m.total_return_pct >= 0 ? 'text-ag-up' : 'text-ag-down'
                }`}
              >
                {m.total_return_pct >= 0 ? '+' : ''}
                {m.total_return_pct.toFixed(2)}%
                <span className="ml-1.5 text-xs font-normal text-ag-muted">
                  ({m.annualized_return_pct >= 0 ? '+' : ''}
                  {m.annualized_return_pct.toFixed(1)}%)
                </span>
              </div>
            </div>

            <div className="rounded-xl bg-ag-elevated border border-ag-border p-3">
              <div className="text-[11px] text-ag-muted">相对沪深300超额</div>
              <div
                className={`mt-1 text-lg font-bold ${
                  m.excess_return_pct >= 0 ? 'text-ag-up' : 'text-ag-down'
                }`}
              >
                {m.excess_return_pct >= 0 ? '+' : ''}
                {m.excess_return_pct.toFixed(2)}%
                <span className="ml-1.5 text-xs font-normal text-ag-muted">
                  (基准 {m.benchmark_return_pct.toFixed(1)}%)
                </span>
              </div>
            </div>

            <div className="rounded-xl bg-ag-elevated border border-ag-border p-3">
              <div className="text-[11px] text-ag-muted">最大回撤 / 夏普比率</div>
              <div className="mt-1 text-base font-bold text-ag-down">
                -{m.max_drawdown_pct.toFixed(2)}%
                <span className="ml-2 text-xs font-normal text-ag-text">
                  Sharpe {m.sharpe_ratio.toFixed(2)}
                </span>
              </div>
            </div>

            <div className="rounded-xl bg-ag-elevated border border-ag-border p-3">
              <div className="text-[11px] text-ag-muted">胜率 / 盈亏比</div>
              <div className="mt-1 text-base font-bold text-white">
                {m.win_rate_pct.toFixed(1)}%
                <span className="ml-2 text-xs font-normal text-ag-muted">
                  盈亏比 {m.profit_loss_ratio} ({m.total_round_trips}回合)
                </span>
              </div>
            </div>
          </div>

          <div className="text-[11px] text-ag-muted flex items-center justify-between pt-1 border-t border-ag-border/60 num-tabular">
            <span>摩擦成本 (万2.5最低5元佣金 + 卖出万5印花税)</span>
            <span className="text-ag-text font-medium">{m.total_fees.toFixed(2)} 元</span>
          </div>
        </section>
      )}

      {/* Recent Trades List */}
      {btResult && btResult.trades.length > 0 && (
        <section className="rounded-2xl border border-ag-border bg-ag-panel p-4 space-y-2.5">
          <h3 className="text-xs font-bold text-white">
            真实撮合交易明细 ({btResult.trades.length} 笔)
          </h3>
          <div className="space-y-2 max-h-64 overflow-y-auto pr-1">
            {[...btResult.trades].reverse().map((tr, i) => (
              <div
                key={`${tr.date}-${tr.action}-${i}`}
                className="rounded-xl bg-ag-elevated border border-ag-border px-3 py-2 text-xs flex items-center justify-between gap-2 num-tabular"
              >
                <div>
                  <div className="flex items-center gap-2">
                    <span
                      className={`px-1.5 py-0.5 rounded text-[10px] font-bold ${
                        tr.action === 'BUY'
                          ? 'bg-ag-up/20 text-ag-up'
                          : 'bg-ag-down/20 text-ag-down'
                      }`}
                    >
                      {tr.action === 'BUY' ? '买入' : '卖出'}
                    </span>
                    <span className="font-semibold text-white">{tr.date}</span>
                    <span className="text-ag-muted">
                      {tr.price.toFixed(2)}元 × {tr.shares}股
                    </span>
                  </div>
                  <p className="text-[11px] text-ag-muted mt-0.5">{tr.reason}</p>
                </div>

                <div className="text-right">
                  {tr.action === 'SELL' ? (
                    <div
                      className={`font-bold ${
                        tr.realized_pnl >= 0 ? 'text-ag-up' : 'text-ag-down'
                      }`}
                    >
                      {tr.realized_pnl >= 0 ? '+' : ''}
                      {tr.realized_pnl.toFixed(0)}元 ({tr.return_pct >= 0 ? '+' : ''}
                      {tr.return_pct.toFixed(1)}%)
                    </div>
                  ) : (
                    <div className="text-ag-muted">冻结T+1</div>
                  )}
                  <div className="text-[10px] text-ag-muted">税费 {tr.total_fee.toFixed(2)}</div>
                </div>
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  );
};
