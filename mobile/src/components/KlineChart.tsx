import React, { useEffect, useRef, useState } from 'react';
import {
  ColorType,
  CrosshairMode,
  createChart,
  type IChartApi,
  type SeriesMarker,
  type Time,
} from 'lightweight-charts';
import type { KlineBar, TradeRecord } from '../types/api';

interface KlineChartProps {
  bars: KlineBar[];
  trades?: TradeRecord[];
  height?: number;
}

export const KlineChart: React.FC<KlineChartProps> = ({ bars, trades = [], height = 340 }) => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const [legendBar, setLegendBar] = useState<KlineBar | null>(null);

  useEffect(() => {
    if (bars.length > 0) {
      setLegendBar(bars[bars.length - 1]);
    } else {
      setLegendBar(null);
    }
  }, [bars]);

  useEffect(() => {
    const container = containerRef.current;
    if (!container || bars.length === 0) return;

    const chart = createChart(container, {
      width: container.clientWidth,
      height,
      layout: {
        background: { type: ColorType.Solid, color: '#121824' },
        textColor: '#8B9BB4',
        fontSize: 11,
      },
      grid: {
        vertLines: { color: '#1C2536' },
        horzLines: { color: '#1C2536' },
      },
      crosshair: {
        mode: CrosshairMode.Normal,
      },
      rightPriceScale: {
        borderColor: '#232E42',
        scaleMargins: { top: 0.08, bottom: 0.26 },
      },
      timeScale: {
        borderColor: '#232E42',
        timeVisible: false,
        rightOffset: 3,
      },
      handleScroll: {
        mouseWheel: true,
        pressedMouseMove: true,
        horzTouchDrag: true,
        vertTouchDrag: false,
      },
      handleScale: {
        axisPressedMouseMove: true,
        mouseWheel: true,
        pinch: true,
      },
    });
    chartRef.current = chart;

    // 1. A-Share Candlestick Series (Red Up #F04438 / Green Down #12B76A)
    const candleSeries = chart.addCandlestickSeries({
      upColor: '#F04438',
      downColor: '#12B76A',
      borderUpColor: '#F04438',
      borderDownColor: '#12B76A',
      wickUpColor: '#F04438',
      wickDownColor: '#12B76A',
    });

    candleSeries.setData(
      bars.map((b) => ({
        time: b.date as Time,
        open: b.open,
        high: b.high,
        low: b.low,
        close: b.close,
      }))
    );

    // 2. Moving Average Overlays (MA5 / MA10 / MA20)
    const ma5Series = chart.addLineSeries({
      color: '#F59E0B',
      lineWidth: 1,
      priceLineVisible: false,
      lastValueVisible: false,
    });
    const ma10Series = chart.addLineSeries({
      color: '#38BDF8',
      lineWidth: 1,
      priceLineVisible: false,
      lastValueVisible: false,
    });
    const ma20Series = chart.addLineSeries({
      color: '#C084FC',
      lineWidth: 2,
      priceLineVisible: false,
      lastValueVisible: false,
    });

    ma5Series.setData(
      bars
        .filter((b) => b.ma5 != null)
        .map((b) => ({ time: b.date as Time, value: Number(b.ma5) }))
    );
    ma10Series.setData(
      bars
        .filter((b) => b.ma10 != null)
        .map((b) => ({ time: b.date as Time, value: Number(b.ma10) }))
    );
    ma20Series.setData(
      bars
        .filter((b) => b.ma20 != null)
        .map((b) => ({ time: b.date as Time, value: Number(b.ma20) }))
    );

    // 3. Volume Sub-pane Histogram
    const volSeries = chart.addHistogramSeries({
      priceFormat: { type: 'volume' },
      priceScaleId: 'volume',
      priceLineVisible: false,
      lastValueVisible: false,
    });
    chart.priceScale('volume').applyOptions({
      scaleMargins: { top: 0.78, bottom: 0.01 },
    });
    volSeries.setData(
      bars.map((b) => ({
        time: b.date as Time,
        value: b.volume,
        color: b.close >= b.open ? 'rgba(240, 68, 56, 0.48)' : 'rgba(18, 183, 106, 0.48)',
      }))
    );

    // 4. Buy / Sell Triangle Markers (prefer actual backtest filled trades; fallback to raw strategy signals)
    const markers: SeriesMarker<Time>[] = [];
    if (trades.length > 0) {
      for (const tr of trades) {
        markers.push({
          time: tr.date as Time,
          position: tr.action === 'BUY' ? 'belowBar' : 'aboveBar',
          color: tr.action === 'BUY' ? '#F04438' : '#12B76A',
          shape: tr.action === 'BUY' ? 'arrowUp' : 'arrowDown',
          text: tr.action === 'BUY' ? `买 ${tr.price.toFixed(1)}` : `卖 ${tr.price.toFixed(1)}`,
        });
      }
    } else {
      for (const b of bars) {
        if (b.signal === 1) {
          markers.push({
            time: b.date as Time,
            position: 'belowBar',
            color: '#F04438',
            shape: 'arrowUp',
            text: '买点',
          });
        } else if (b.signal === -1) {
          markers.push({
            time: b.date as Time,
            position: 'aboveBar',
            color: '#12B76A',
            shape: 'arrowDown',
            text: '卖点',
          });
        }
      }
    }
    markers.sort((a, b) => String(a.time).localeCompare(String(b.time)));
    candleSeries.setMarkers(markers);

    // Crosshair hover legend update
    const barByDate = new Map(bars.map((b) => [b.date, b]));
    chart.subscribeCrosshairMove((param) => {
      if (!param.time) {
        setLegendBar(bars[bars.length - 1]);
        return;
      }
      const hit = barByDate.get(String(param.time));
      if (hit) setLegendBar(hit);
    });

    chart.timeScale().fitContent();

    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        chart.applyOptions({ width: entry.contentRect.width });
      }
    });
    ro.observe(container);

    return () => {
      ro.disconnect();
      chart.remove();
      chartRef.current = null;
    };
  }, [bars, trades, height]);

  return (
    <div className="rounded-xl border border-ag-border bg-ag-panel overflow-hidden">
      {legendBar && (
        <div className="px-3 py-2 border-b border-ag-border/70 text-[11px] num-tabular flex flex-wrap items-center gap-x-3 gap-y-1 bg-ag-elevated/60">
          <span className="text-ag-muted font-medium">{legendBar.date}</span>
          <span>
            收{' '}
            <strong className={legendBar.pct_chg >= 0 ? 'text-ag-up' : 'text-ag-down'}>
              {legendBar.close.toFixed(2)}
            </strong>
          </span>
          <span className={legendBar.pct_chg >= 0 ? 'text-ag-up' : 'text-ag-down'}>
            {legendBar.pct_chg >= 0 ? '+' : ''}
            {legendBar.pct_chg.toFixed(2)}%
          </span>
          <span className="text-[#F59E0B]">MA5:{legendBar.ma5?.toFixed(2) ?? '-'}</span>
          <span className="text-[#38BDF8]">MA10:{legendBar.ma10?.toFixed(2) ?? '-'}</span>
          <span className="text-[#C084FC]">MA20:{legendBar.ma20?.toFixed(2) ?? '-'}</span>
        </div>
      )}
      <div ref={containerRef} className="w-full" style={{ height }} />
    </div>
  );
};
