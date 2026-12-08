import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Plus,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Trash2,
  X,
  Zap,
} from 'lucide-react';
import { api } from '../lib/apiClient';
import type { DisciplineTemplate, IntradayGuardrails, PositionItem } from '../types/api';

export const DisciplinePage: React.FC = () => {
  const [activePool, setActivePool] = useState<'HOLDING' | 'WATCHLIST'>('HOLDING');
  const [positions, setPositions] = useState<PositionItem[]>([]);
  const [templates, setTemplates] = useState<DisciplineTemplate[]>([]);
  const [guardrails, setGuardrails] = useState<IntradayGuardrails | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  // Patrol & Intraday Sentinel Banner
  const [patrolLoading, setPatrolLoading] = useState(false);
  const [patrolPreview, setPatrolPreview] = useState<string>('');
  const [intradayCards, setIntradayCards] = useState<
    {
      symbol: string;
      name: string;
      conclusion_tag: string;
      severity: string;
      action_headline: string;
      key_metrics_line: string;
      suppression_reason: string;
    }[]
  >([]);

  // Add/Edit Modal State
  const [showModal, setShowModal] = useState(false);
  const [selectedTplId, setSelectedTplId] = useState<string>('');
  const [formSymbol, setFormSymbol] = useState('');
  const [formName, setFormName] = useState('');
  const [formPool, setFormPool] = useState<'HOLDING' | 'WATCHLIST'>('HOLDING');
  const [formCost, setFormCost] = useState('');
  const [formShares, setFormShares] = useState('1000');
  const [formStopPct, setFormStopPct] = useState('7.0');
  const [formStopPrice, setFormStopPrice] = useState('');
  const [formMaPeriod, setFormMaPeriod] = useState('20');
  const [formMaxPos, setFormMaxPos] = useState('20');
  const [formPeriod, setFormPeriod] = useState('波段2~4周');
  const [formTp1, setFormTp1] = useState('10');
  const [formTp2, setFormTp2] = useState('20');
  const [formTrailingDd, setFormTrailingDd] = useState('5.0');
  const [formLogic, setFormLogic] = useState('');
  const [formNotes, setFormNotes] = useState('');
  const [submitting, setSubmitting] = useState(false);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const [posRes, tplRes] = await Promise.all([
        api.getPositions('ALL', true),
        api.getTemplates(),
      ]);
      setPositions(posRes.positions);
      setTemplates(tplRes.templates);
      setGuardrails(tplRes.intraday_guardrails);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const applyTemplate = (tpl: DisciplineTemplate) => {
    setSelectedTplId(tpl.template_id);
    setFormStopPct(String(tpl.hard_stop_loss_pct));
    setFormMaPeriod(String(tpl.ma_defense_period));
    setFormMaxPos(String(tpl.max_position_pct));
    setFormPeriod(tpl.expected_holding_period);
    setFormTrailingDd(String(tpl.trailing_drawdown_pct));
    if (tpl.take_profit_tiers.length >= 1) {
      setFormTp1(String(tpl.take_profit_tiers[0].profit_pct));
    }
    if (tpl.take_profit_tiers.length >= 2) {
      setFormTp2(String(tpl.take_profit_tiers[1].profit_pct));
    }
    setFormLogic(tpl.buy_logic_template);
    setFormNotes(`一键套用纪律模板：【${tpl.name}】`);
  };

  const openAddModal = (defaultPool: 'HOLDING' | 'WATCHLIST') => {
    setFormPool(defaultPool);
    setFormSymbol('');
    setFormName('');
    setFormCost('');
    setFormShares(defaultPool === 'HOLDING' ? '1000' : '0');
    setFormStopPrice('');
    setSelectedTplId('');
    if (templates.length > 0) {
      applyTemplate(templates[0]);
    }
    setShowModal(true);
  };

  const handleSavePosition = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!formSymbol.trim()) return;
    setSubmitting(true);
    setError('');
    try {
      const tiers = [];
      if (Number(formTp1) > 0) {
        tiers.push({
          profit_pct: Number(formTp1),
          sell_ratio: 0.33,
          label: `盈利达${formTp1}%减仓1/3锁定利润`,
        });
      }
      if (Number(formTp2) > 0) {
        tiers.push({
          profit_pct: Number(formTp2),
          sell_ratio: 0.5,
          label: `盈利达${formTp2}%再减半仓顺势移动止盈`,
        });
      }

      await api.upsertPosition({
        symbol: formSymbol.trim(),
        name: formName.trim(),
        pool_type: formPool,
        template_id: selectedTplId || null,
        cost_price: Number(formCost) || 0,
        shares: Number(formShares) || 0,
        hard_stop_loss_pct: Number(formStopPct) || null,
        hard_stop_loss_price: formStopPrice.trim() ? Number(formStopPrice) : null,
        ma_defense_period: Number(formMaPeriod) || null,
        max_position_pct: Number(formMaxPos) || 20,
        expected_holding_period: formPeriod.trim(),
        take_profit_tiers: tiers,
        trailing_drawdown_pct: Number(formTrailingDd) || 5.0,
        buy_logic: formLogic.trim(),
        notes: formNotes.trim(),
      });
      setShowModal(false);
      setActivePool(formPool);
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSubmitting(false);
    }
  };

  const handleDelete = async (symbol: string, pool: 'HOLDING' | 'WATCHLIST') => {
    if (!window.confirm(`确认从${pool === 'HOLDING' ? '持仓池' : '观察池'}移除 ${symbol} 吗？`)) {
      return;
    }
    try {
      await api.deletePosition(symbol, pool);
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const handleRunPatrol = async () => {
    setPatrolLoading(true);
    setError('');
    try {
      const [patrolRes, intraRes] = await Promise.all([
        api.runPatrol(true, false),
        api.runIntradayCheck(false, true),
      ]);
      setPatrolPreview(patrolRes.markdown_preview);
      setIntradayCards(intraRes.decision_cards);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setPatrolLoading(false);
    }
  };

  const holdings = positions.filter((p) => p.pool_type === 'HOLDING');
  const filteredList = positions.filter((p) => p.pool_type === activePool);

  const totalPnlAmount = holdings.reduce(
    (acc, item) => acc + (item.snapshot?.pnl_amount ?? 0),
    0
  );
  const breachedCount = holdings.filter(
    (item) => (item.snapshot?.safety_cushion_pct ?? 99) <= 0
  ).length;

  return (
    <div className="space-y-4 pb-6">
      {/* Top Portfolio Summary & 1-Tap Patrol Action */}
      <section className="rounded-2xl border border-ag-border bg-ag-panel p-4 shadow-lg shadow-black/30">
        <div className="flex items-start justify-between gap-3">
          <div>
            <p className="text-xs text-ag-muted">持仓浮动总盈亏 ({holdings.length} 只持仓)</p>
            <p
              className={`mt-1 text-2xl font-bold num-tabular ${
                totalPnlAmount > 0
                  ? 'text-ag-up'
                  : totalPnlAmount < 0
                  ? 'text-ag-down'
                  : 'text-ag-text'
              }`}
            >
              {totalPnlAmount > 0 ? '+' : ''}
              {totalPnlAmount.toLocaleString('zh-CN', {
                minimumFractionDigits: 2,
                maximumFractionDigits: 2,
              })}{' '}
              <span className="text-xs font-normal text-ag-muted">元</span>
            </p>
          </div>
          <button
            type="button"
            onClick={() => openAddModal(activePool)}
            className="min-h-[42px] px-3.5 rounded-xl bg-ag-accent hover:bg-blue-500 active:scale-[0.98] text-white text-xs font-semibold flex items-center gap-1.5 transition"
          >
            <Plus className="w-4 h-4" />
            新增纪律卡
          </button>
        </div>

        {guardrails && (
          <div className="mt-3 pt-2.5 border-t border-ag-border/70 flex flex-wrap items-center gap-2 text-[11px] text-ag-muted">
            <span className="px-2 py-0.5 rounded-md bg-ag-elevated border border-ag-border">
              哨兵 {Math.round(guardrails.poll_interval_seconds / 60)}分钟/次
            </span>
            <span className="px-2 py-0.5 rounded-md bg-ag-elevated border border-ag-border">
              {guardrails.ma_breakdown_confirm_time} 尾盘破位确认
            </span>
            <span className="px-2 py-0.5 rounded-md bg-ag-elevated border border-ag-border">
              +{guardrails.max_entry_day_pct_chg}% 防追高锁
            </span>
            {breachedCount > 0 && (
              <span className="px-2 py-0.5 rounded-md bg-ag-up/20 text-ag-up font-semibold">
                {breachedCount} 只触及止损红线
              </span>
            )}
          </div>
        )}

        <div className="mt-3 grid grid-cols-2 gap-2.5">
          <button
            type="button"
            disabled={patrolLoading}
            onClick={handleRunPatrol}
            className="min-h-[44px] rounded-xl bg-ag-up/15 border border-ag-up/40 text-ag-up font-semibold text-xs flex items-center justify-center gap-1.5 active:scale-[0.99] transition disabled:opacity-50"
          >
            <Zap className="w-4 h-4" />
            {patrolLoading ? '正在巡检...' : '一键风控巡检 & 推送'}
          </button>
          <button
            type="button"
            disabled={loading}
            onClick={loadAll}
            className="min-h-[44px] rounded-xl bg-ag-elevated border border-ag-border text-ag-text font-medium text-xs flex items-center justify-center gap-1.5 active:scale-[0.99] transition disabled:opacity-50"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            刷新实时安全垫
          </button>
        </div>
      </section>

      {error && (
        <div className="rounded-xl border border-ag-up/50 bg-ag-up/10 px-3.5 py-2.5 text-xs text-red-200 flex items-start gap-2">
          <AlertTriangle className="w-4 h-4 text-ag-up shrink-0 mt-0.5" />
          <span>{error}</span>
        </div>
      )}

      {/* Conclusion-First Intraday Sentinel Decision Cards (when triggered) */}
      {(intradayCards.length > 0 || patrolPreview) && (
        <section className="rounded-2xl border border-ag-accent/40 bg-ag-panel p-3.5 space-y-2.5">
          <div className="flex items-center justify-between">
            <h2 className="text-xs font-semibold text-ag-text flex items-center gap-1.5">
              <ShieldAlert className="w-4 h-4 text-ag-accent" />
              巡检结论先行决策卡
            </h2>
            <button
              type="button"
              onClick={() => {
                setIntradayCards([]);
                setPatrolPreview('');
              }}
              className="text-ag-muted hover:text-white p-1"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
          {intradayCards.map((c) => (
            <div
              key={`${c.symbol}-${c.conclusion_tag}`}
              className="rounded-xl bg-ag-elevated border border-ag-border p-3 text-xs space-y-1"
            >
              <div className="font-semibold text-ag-text">{c.action_headline}</div>
              <div className="text-ag-muted num-tabular">{c.key_metrics_line}</div>
              {c.suppression_reason && (
                <div className="text-[11px] text-ag-warn">{c.suppression_reason}</div>
              )}
            </div>
          ))}
        </section>
      )}

      {/* Segmented Pool Switcher */}
      <div className="grid grid-cols-2 p-1 rounded-xl bg-ag-panel border border-ag-border">
        <button
          type="button"
          onClick={() => setActivePool('HOLDING')}
          className={`min-h-[38px] rounded-lg text-xs font-semibold transition ${
            activePool === 'HOLDING'
              ? 'bg-ag-elevated text-white shadow'
              : 'text-ag-muted hover:text-ag-text'
          }`}
        >
          实盘持仓池 ({positions.filter((p) => p.pool_type === 'HOLDING').length})
        </button>
        <button
          type="button"
          onClick={() => setActivePool('WATCHLIST')}
          className={`min-h-[38px] rounded-lg text-xs font-semibold transition ${
            activePool === 'WATCHLIST'
              ? 'bg-ag-elevated text-white shadow'
              : 'text-ag-muted hover:text-ag-text'
          }`}
        >
          观察自选池 ({positions.filter((p) => p.pool_type === 'WATCHLIST').length})
        </button>
      </div>

      {/* Position Cards */}
      {filteredList.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-ag-border bg-ag-panel/50 py-10 px-4 text-center space-y-2">
          <ShieldCheck className="w-8 h-8 text-ag-muted mx-auto" />
          <p className="text-sm font-medium text-ag-text">
            当前{activePool === 'HOLDING' ? '持仓池' : '观察池'}暂无标的
          </p>
          <p className="text-xs text-ag-muted">
            无计划不交易，点击右上角「新增纪律卡」一键套用纪律模板
          </p>
        </div>
      ) : (
        <div className="space-y-3">
          {filteredList.map((pos) => {
            const snap = pos.snapshot;
            const pnlPct = snap?.pnl_pct ?? 0;
            const dayPct = snap?.day_pct_chg ?? 0;
            const cushion = snap?.safety_cushion_pct;
            const isBreached = cushion != null && cushion <= 0;
            const isDangerNear = cushion != null && cushion > 0 && cushion <= 3.5;
            const barWidthPct =
              cushion == null ? 0 : isBreached ? 100 : Math.min(Math.max((cushion / 20) * 100, 6), 100);

            return (
              <article
                key={`${pos.pool_type}-${pos.symbol}`}
                className={`rounded-2xl border p-4 space-y-3 transition ${
                  isBreached
                    ? 'border-ag-up bg-ag-up/10'
                    : 'border-ag-border bg-ag-panel'
                }`}
              >
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <div className="flex items-center gap-2">
                      <h3 className="text-base font-bold text-white">
                        {pos.name || pos.symbol}
                      </h3>
                      <span className="text-xs text-ag-muted num-tabular">{pos.symbol}</span>
                      {pos.ma_defense_period && (
                        <span className="text-[10px] px-1.5 py-0.5 rounded bg-ag-elevated border border-ag-border text-ag-muted">
                          MA{pos.ma_defense_period}防守
                        </span>
                      )}
                    </div>
                    <p className="text-[11px] text-ag-muted mt-0.5 num-tabular">
                      成本 {pos.cost_price.toFixed(2)} · {pos.shares} 股 · 仓位上限{' '}
                      {pos.max_position_pct}%
                    </p>
                  </div>

                  <div className="text-right num-tabular">
                    <div
                      className={`text-base font-bold ${
                        dayPct > 0 ? 'text-ag-up' : dayPct < 0 ? 'text-ag-down' : 'text-ag-text'
                      }`}
                    >
                      {snap ? snap.latest_price.toFixed(2) : '--'}
                      <span className="ml-1.5 text-xs font-medium">
                        {snap ? `${dayPct >= 0 ? '+' : ''}${dayPct.toFixed(2)}%` : ''}
                      </span>
                    </div>
                    {pos.pool_type === 'HOLDING' && snap && (
                      <div
                        className={`text-xs font-semibold ${
                          pnlPct > 0 ? 'text-ag-up' : pnlPct < 0 ? 'text-ag-down' : 'text-ag-muted'
                        }`}
                      >
                        浮盈亏 {pnlPct >= 0 ? '+' : ''}
                        {pnlPct.toFixed(2)}% ({snap.pnl_amount >= 0 ? '+' : ''}
                        {Math.round(snap.pnl_amount)}元)
                      </div>
                    )}
                  </div>
                </div>

                {/* Safety Cushion Progress Bar */}
                {pos.effective_stop_price != null && (
                  <div className="space-y-1.5">
                    <div className="flex items-center justify-between text-[11px] num-tabular">
                      <span className="text-ag-muted">
                        硬止损红线 <strong className="text-ag-text">{pos.effective_stop_price.toFixed(2)}</strong> 元
                        {snap?.ma_defense_value != null && (
                          <> · MA{pos.ma_defense_period} {snap.ma_defense_value.toFixed(2)}</>
                        )}
                      </span>
                      <span
                        className={`font-semibold ${
                          isBreached
                            ? 'text-ag-up'
                            : isDangerNear
                            ? 'text-ag-warn'
                            : 'text-sky-400'
                        }`}
                      >
                        {cushion == null
                          ? '待评估'
                          : isBreached
                          ? `已击穿止损 (${cushion.toFixed(2)}%)`
                          : `安全垫 +${cushion.toFixed(2)}%`}
                      </span>
                    </div>
                    <div className="h-2 w-full rounded-full bg-ag-bg overflow-hidden border border-ag-border/60">
                      <div
                        className={`h-full rounded-full transition-all duration-300 ${
                          isBreached
                            ? 'bg-ag-up'
                            : isDangerNear
                            ? 'bg-ag-warn'
                            : 'bg-ag-accent'
                        }`}
                        style={{ width: `${barWidthPct}%` }}
                      />
                    </div>
                  </div>
                )}

                {/* Pre-trade Discipline Card Quote */}
                <div className="rounded-xl bg-ag-elevated/80 border border-ag-border/80 px-3 py-2 text-xs text-ag-muted leading-relaxed">
                  <span className="text-ag-text font-medium">买入纪律：</span>
                  {pos.buy_logic || '未填写买入逻辑'}
                  {pos.expected_holding_period && (
                    <span className="ml-1.5 text-[11px] text-sky-400">
                      [{pos.expected_holding_period}]
                    </span>
                  )}
                </div>

                {/* Triggered Alert Pills & Delete */}
                <div className="flex items-center justify-between gap-2 pt-0.5">
                  <div className="flex flex-wrap gap-1.5">
                    {snap?.alerts && snap.alerts.length > 0 ? (
                      snap.alerts.map((al) => (
                        <span
                          key={al.rule_code}
                          className={`inline-flex items-center gap-1 text-[11px] px-2 py-0.5 rounded-md font-medium ${
                            al.severity === 'CRITICAL'
                              ? 'bg-ag-up/20 text-ag-up border border-ag-up/40'
                              : al.severity === 'MEDIUM'
                              ? 'bg-emerald-500/15 text-emerald-300 border border-emerald-500/30'
                              : 'bg-ag-warn/15 text-ag-warn border border-ag-warn/30'
                          }`}
                        >
                          <AlertTriangle className="w-3 h-3" />
                          {al.rule_code === 'HARD_STOP_LOSS'
                            ? '硬止损触发·立即离场'
                            : al.rule_code.startsWith('TIER_TP')
                            ? '分批止盈达标'
                            : al.rule_code}
                        </span>
                      ))
                    ) : (
                      <span className="inline-flex items-center gap-1 text-[11px] text-ag-muted">
                        <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400" />
                        纪律状态正常
                      </span>
                    )}
                  </div>

                  <button
                    type="button"
                    onClick={() => handleDelete(pos.symbol, pos.pool_type)}
                    className="p-1.5 rounded-lg text-ag-muted hover:text-ag-up hover:bg-ag-up/10 transition"
                    aria-label="删除纪律卡"
                  >
                    <Trash2 className="w-4 h-4" />
                  </button>
                </div>
              </article>
            );
          })}
        </div>
      )}

      {/* Bottom Sheet Modal: Add Position / Watchlist with 1-Click Discipline Templates */}
      {showModal && (
        <div className="fixed inset-0 z-50 bg-black/75 flex items-end justify-center">
          <div className="w-full max-w-lg max-h-[90vh] overflow-y-auto rounded-t-3xl border-t border-ag-border bg-ag-panel p-4 pb-8 space-y-4 animate-in slide-in-from-bottom duration-200">
            <div className="flex items-center justify-between">
              <h2 className="text-base font-bold text-white">新增持仓 / 自选纪律卡</h2>
              <button
                type="button"
                onClick={() => setShowModal(false)}
                className="p-1.5 rounded-full bg-ag-elevated text-ag-muted hover:text-white"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {/* 1-Click Discipline Template Capsules */}
            <div className="space-y-2">
              <div className="text-xs font-semibold text-sky-400 flex items-center gap-1.5">
                <Sparkles className="w-3.5 h-3.5" />
                一键套用纪律模板（点击自动填充参数，支持下方微调）
              </div>
              <div className="flex flex-wrap gap-2">
                {templates.map((tpl) => {
                  const active = selectedTplId === tpl.template_id;
                  return (
                    <button
                      key={tpl.template_id}
                      type="button"
                      onClick={() => applyTemplate(tpl)}
                      className={`min-h-[36px] px-3 py-1.5 rounded-full text-xs font-medium border transition flex items-center gap-1.5 ${
                        active
                          ? 'bg-ag-accent text-white border-ag-accent shadow-md shadow-blue-900/40'
                          : 'bg-ag-elevated text-ag-text border-ag-border hover:border-ag-accent/60'
                      }`}
                    >
                      <span>{tpl.name}</span>
                      <span
                        className={`text-[10px] px-1.5 py-0.2 rounded-full ${
                          active ? 'bg-white/20 text-white' : 'bg-ag-bg text-ag-muted'
                        }`}
                      >
                        {tpl.badge}
                      </span>
                    </button>
                  );
                })}
              </div>
            </div>

            <form onSubmit={handleSavePosition} className="space-y-3 text-xs">
              <div className="grid grid-cols-3 gap-2.5">
                <div>
                  <label className="block text-ag-muted mb-1">池子类型</label>
                  <select
                    value={formPool}
                    onChange={(e) => setFormPool(e.target.value as 'HOLDING' | 'WATCHLIST')}
                    className="w-full h-10 rounded-xl bg-ag-elevated border border-ag-border px-2.5 text-white"
                  >
                    <option value="HOLDING">实盘持仓</option>
                    <option value="WATCHLIST">观察自选</option>
                  </select>
                </div>
                <div>
                  <label className="block text-ag-muted mb-1">股票代码 *</label>
                  <input
                    required
                    placeholder="如 600519"
                    value={formSymbol}
                    onChange={(e) => setFormSymbol(e.target.value)}
                    className="w-full h-10 rounded-xl bg-ag-elevated border border-ag-border px-3 text-white num-tabular"
                  />
                </div>
                <div>
                  <label className="block text-ag-muted mb-1">股票名称</label>
                  <input
                    placeholder="如 贵州茅台"
                    value={formName}
                    onChange={(e) => setFormName(e.target.value)}
                    className="w-full h-10 rounded-xl bg-ag-elevated border border-ag-border px-3 text-white"
                  />
                </div>
              </div>

              {formPool === 'HOLDING' && (
                <div className="grid grid-cols-2 gap-2.5">
                  <div>
                    <label className="block text-ag-muted mb-1">成本价 (元)</label>
                    <input
                      type="number"
                      step="0.001"
                      placeholder="买入均价"
                      value={formCost}
                      onChange={(e) => setFormCost(e.target.value)}
                      className="w-full h-10 rounded-xl bg-ag-elevated border border-ag-border px-3 text-white num-tabular"
                    />
                  </div>
                  <div>
                    <label className="block text-ag-muted mb-1">持仓股数 (100整数倍)</label>
                    <input
                      type="number"
                      step="100"
                      value={formShares}
                      onChange={(e) => setFormShares(e.target.value)}
                      className="w-full h-10 rounded-xl bg-ag-elevated border border-ag-border px-3 text-white num-tabular"
                    />
                  </div>
                </div>
              )}

              <div className="grid grid-cols-3 gap-2.5">
                <div>
                  <label className="block text-ag-muted mb-1">硬止损比例 (%)</label>
                  <input
                    type="number"
                    step="0.5"
                    value={formStopPct}
                    onChange={(e) => setFormStopPct(e.target.value)}
                    className="w-full h-10 rounded-xl bg-ag-elevated border border-ag-border px-3 text-white num-tabular"
                  />
                </div>
                <div>
                  <label className="block text-ag-muted mb-1">指定止损价(可选)</label>
                  <input
                    type="number"
                    step="0.01"
                    placeholder="绝对价格"
                    value={formStopPrice}
                    onChange={(e) => setFormStopPrice(e.target.value)}
                    className="w-full h-10 rounded-xl bg-ag-elevated border border-ag-border px-3 text-white num-tabular"
                  />
                </div>
                <div>
                  <label className="block text-ag-muted mb-1">防守均线 (MA)</label>
                  <input
                    type="number"
                    step="1"
                    value={formMaPeriod}
                    onChange={(e) => setFormMaPeriod(e.target.value)}
                    className="w-full h-10 rounded-xl bg-ag-elevated border border-ag-border px-3 text-white num-tabular"
                  />
                </div>
              </div>

              <div className="grid grid-cols-3 gap-2.5">
                <div>
                  <label className="block text-ag-muted mb-1">一档止盈 (%)</label>
                  <input
                    type="number"
                    step="1"
                    value={formTp1}
                    onChange={(e) => setFormTp1(e.target.value)}
                    className="w-full h-10 rounded-xl bg-ag-elevated border border-ag-border px-3 text-white num-tabular"
                  />
                </div>
                <div>
                  <label className="block text-ag-muted mb-1">二档止盈 (%)</label>
                  <input
                    type="number"
                    step="1"
                    value={formTp2}
                    onChange={(e) => setFormTp2(e.target.value)}
                    className="w-full h-10 rounded-xl bg-ag-elevated border border-ag-border px-3 text-white num-tabular"
                  />
                </div>
                <div>
                  <label className="block text-ag-muted mb-1">高点回撤止盈(%)</label>
                  <input
                    type="number"
                    step="0.5"
                    value={formTrailingDd}
                    onChange={(e) => setFormTrailingDd(e.target.value)}
                    className="w-full h-10 rounded-xl bg-ag-elevated border border-ag-border px-3 text-white num-tabular"
                  />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-2.5">
                <div>
                  <label className="block text-ag-muted mb-1">预期持仓周期</label>
                  <input
                    value={formPeriod}
                    onChange={(e) => setFormPeriod(e.target.value)}
                    className="w-full h-10 rounded-xl bg-ag-elevated border border-ag-border px-3 text-white"
                  />
                </div>
                <div>
                  <label className="block text-ag-muted mb-1">计划仓位上限 (%)</label>
                  <input
                    type="number"
                    step="5"
                    value={formMaxPos}
                    onChange={(e) => setFormMaxPos(e.target.value)}
                    className="w-full h-10 rounded-xl bg-ag-elevated border border-ag-border px-3 text-white num-tabular"
                  />
                </div>
              </div>

              <div>
                <label className="block text-ag-muted mb-1">
                  买入逻辑与预设纪律（触发止损时将原样置顶提醒自己）
                </label>
                <textarea
                  rows={2}
                  required
                  value={formLogic}
                  onChange={(e) => setFormLogic(e.target.value)}
                  className="w-full rounded-xl bg-ag-elevated border border-ag-border p-2.5 text-white leading-relaxed"
                />
              </div>

              <button
                type="submit"
                disabled={submitting}
                className="w-full min-h-[46px] rounded-xl bg-ag-accent hover:bg-blue-500 text-white font-semibold text-sm transition disabled:opacity-50"
              >
                {submitting ? '正在保存纪律卡...' : '确认签署并保存交易纪律'}
              </button>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};
