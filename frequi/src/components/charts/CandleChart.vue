<script setup lang="ts">
/**
 * Candle chart on TradingView Lightweight Charts (v5).
 *
 * Main pane: candles, volume (own scale at the bottom of the pane) and the plot_config main_plot
 * indicators. One pane per plot_config subplot. Entry / exit signals and the trades are markers on
 * the candles; an open trade gets price lines for its entry, stop-loss, liquidation and (optional)
 * current rate. The legend top-left shows OHLCV and every indicator at the hovered candle;
 * clicking an indicator (or a pane name) switches it off and on.
 *
 * Not drawn (no Lightweight Charts equivalent): fill_to areas between two indicators and the
 * strategy's plot annotations (mark areas).
 */
import type { ChartSliderPosition, IndicatorConfig, PairHistory, PlotConfig, Trade } from '@/types';
import { ChartType } from '@/types';

import {
  CandlestickSeries,
  createChart,
  createSeriesMarkers,
  CrosshairMode,
  HistogramSeries,
  LineSeries,
  LineStyle,
} from 'lightweight-charts';
import type {
  IChartApi,
  IPriceLine,
  ISeriesApi,
  ISeriesMarkersPluginApi,
  MouseEventParams,
  SeriesMarker,
  SeriesType,
  Time,
  UTCTimestamp,
} from 'lightweight-charts';

const props = defineProps<{
  trades: Trade[];
  dataset: PairHistory;
  heikinAshi: boolean;
  showMarkArea: boolean;
  showCurrentPrice?: boolean;
  useUTC: boolean;
  plotConfig: PlotConfig;
  theme: 'dark' | 'light';
  sliderPosition?: ChartSliderPosition;
  colorUp: string;
  colorDown: string;
  labelSide: 'left' | 'right';
  startCandleCount: number;
}>();

// Signal and trade colours (as in the previous chart)
const ENTRY_COLOR = '#00c853';
const EXIT_COLOR = '#faba25';
const LONG_TRADE_COLOR = '#2962ff';
const SHORT_TRADE_COLOR = '#ad00ff';
const STOPLOSS_COLOR = '#ef5350';
const LIQUIDATION_COLOR = '#ff9800';
const CURRENT_PRICE_COLOR = '#4c9aff';

const container = useTemplateRef<HTMLDivElement>('container');

let chart: IChartApi | undefined;
let candleSeries: ISeriesApi<'Candlestick'> | undefined;
let volumeSeries: ISeriesApi<'Histogram'> | undefined;
let markers: ISeriesMarkersPluginApi<Time> | undefined;
let priceLines: IPriceLine[] = [];
let resizeObserver: ResizeObserver | undefined;
let hoverTime: Time | undefined;

interface IndicatorSeries {
  key: string;
  pane: string; // '' for the main pane, else the subplot name
  paneIndex: number;
  color: string;
  col: number;
  series: ISeriesApi<SeriesType>;
}
let indicatorSeries: IndicatorSeries[] = [];

/** Indicators switched off in the legend, by name; kept in this browser. */
const HIDDEN_KEY = 'ftChartHiddenIndicators';
const hidden = ref(new Set<string>());
try {
  hidden.value = new Set(JSON.parse(localStorage.getItem(HIDDEN_KEY) || '[]') as string[]);
} catch {
  // no storage: everything visible
}

function setHidden(keys: string[], hide: boolean) {
  for (const k of keys) {
    if (hide) hidden.value.add(k);
    else hidden.value.delete(k);
  }
  for (const s of indicatorSeries) {
    if (keys.includes(s.key)) s.series.applyOptions({ visible: !hidden.value.has(s.key) });
  }
  try {
    localStorage.setItem(HIDDEN_KEY, JSON.stringify([...hidden.value]));
  } catch {
    // not kept, still applied
  }
}

/** Click an indicator in the legend to switch it off or on. */
function toggleIndicator(key: string) {
  setHidden([key], !hidden.value.has(key));
}

/** Click a pane name to switch all its indicators off, or on if all are off. */
function togglePane(pane: string) {
  const keys = indicatorSeries.filter((s) => s.pane === pane).map((s) => s.key);
  setHidden(keys, !keys.every((k) => hidden.value.has(k)));
}

/** Legend content (top-left), for the hovered candle or the last one. */
interface LegendRow {
  pane: string;
  top: number; // px from the top of the chart to the top of the pane
  items: { name: string; color: string; value: string }[];
}
const legend = ref<{
  time: string;
  o: string;
  h: string;
  l: string;
  c: string;
  v: string;
  change: string;
  up: boolean;
  panes: LegendRow[];
}>();

const hasData = computed(() => props.dataset !== null && typeof props.dataset === 'object');
const filteredTrades = computed(() => props.trades.filter((t) => t.pair === props.dataset?.pair));

const textColor = computed(() => (props.theme === 'dark' ? '#d1d4dc' : '#131722'));
const gridColor = computed(() => (props.theme === 'dark' ? 'rgba(42, 46, 57, 0.6)' : '#eef0f3'));
const borderColor = computed(() => (props.theme === 'dark' ? '#2a2e39' : '#d6dcde'));
const legendBg = computed(() =>
  props.theme === 'dark' ? 'rgba(19, 23, 34, 0.6)' : 'rgba(255, 255, 255, 0.6)',
);

function toTime(ms: number): UTCTimestamp {
  return Math.floor(ms / 1000) as UTCTimestamp;
}

function pad(n: number) {
  return n.toString().padStart(2, '0');
}

/** Date/time text for the crosshair label and legend, in UTC or local time. */
function formatTime(t: Time, withTime = true): string {
  const d = new Date((t as number) * 1000);
  const [y, m, day, hh, mm] = props.useUTC
    ? [d.getUTCFullYear(), d.getUTCMonth() + 1, d.getUTCDate(), d.getUTCHours(), d.getUTCMinutes()]
    : [d.getFullYear(), d.getMonth() + 1, d.getDate(), d.getHours(), d.getMinutes()];
  const date = `${y}-${pad(m)}-${pad(day)}`;
  return withTime ? `${date} ${pad(hh)}:${pad(mm)}` : date;
}

/** Axis tick labels: TradingView style (year / month / day / time) in UTC or local time. */
function tickMark(t: Time, tickType: number): string {
  const d = new Date((t as number) * 1000);
  const utc = props.useUTC;
  const months = [
    'Jan',
    'Feb',
    'Mar',
    'Apr',
    'May',
    'Jun',
    'Jul',
    'Aug',
    'Sep',
    'Oct',
    'Nov',
    'Dec',
  ];
  const year = utc ? d.getUTCFullYear() : d.getFullYear();
  const month = utc ? d.getUTCMonth() : d.getMonth();
  const day = utc ? d.getUTCDate() : d.getDate();
  const hh = utc ? d.getUTCHours() : d.getHours();
  const mm = utc ? d.getUTCMinutes() : d.getMinutes();
  // TickMarkType: 0 Year, 1 Month, 2 DayOfMonth, 3 Time, 4 TimeWithSeconds
  if (tickType === 0) return `${year}`;
  if (tickType === 1) return months[month] ?? '';
  if (tickType === 2) return `${day}`;
  return `${pad(hh)}:${pad(mm)}`;
}

/** Price precision from the data, so BTC shows 2 decimals and PEPE shows 8. */
function pricePrecision(closes: number[]): { precision: number; minMove: number } {
  const sample = closes.filter((v) => typeof v === 'number' && v > 0).slice(-200);
  const median = sample.sort((a, b) => a - b)[Math.floor(sample.length / 2)] ?? 1;
  let precision = 2;
  if (median < 1) precision = Math.min(10, Math.max(4, Math.ceil(-Math.log10(median)) + 3));
  else if (median < 10) precision = 4;
  else if (median < 1000) precision = 3;
  return { precision, minMove: 1 / 10 ** precision };
}

/** A plottable value: finite numbers, and booleans (signal and filter columns) as 1 / 0. */
function plotValue(value: unknown): number | undefined {
  if (typeof value === 'boolean') return value ? 1 : 0;
  return typeof value === 'number' && Number.isFinite(value) ? value : undefined;
}

function fmt(raw: unknown, precision = 4): string {
  const value = plotValue(raw);
  if (value === undefined) return '—';
  const abs = Math.abs(value);
  if (abs !== 0 && abs < 0.001) return value.toPrecision(4);
  return value.toLocaleString(undefined, { maximumFractionDigits: precision });
}

function fmtVolume(value: unknown): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—';
  const abs = Math.abs(value);
  if (abs >= 1e9) return `${(value / 1e9).toFixed(2)}B`;
  if (abs >= 1e6) return `${(value / 1e6).toFixed(2)}M`;
  if (abs >= 1e3) return `${(value / 1e3).toFixed(2)}K`;
  return value.toFixed(2);
}

function withAlpha(hex: string, alpha: number): string {
  const m = /^#([0-9a-f]{6})$/i.exec(hex);
  if (!m || !m[1]) return hex;
  const n = parseInt(m[1], 16);
  return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${alpha})`;
}

function destroyChart() {
  resizeObserver?.disconnect();
  resizeObserver = undefined;
  chart?.remove();
  chart = undefined;
  candleSeries = undefined;
  volumeSeries = undefined;
  markers = undefined;
  priceLines = [];
  indicatorSeries = [];
}

function createChartInstance() {
  destroyChart();
  if (!container.value || !hasData.value) return;
  const leftLabels = props.labelSide === 'left';
  chart = createChart(container.value, {
    autoSize: true,
    layout: {
      background: { color: 'transparent' },
      textColor: textColor.value,
      fontFamily: 'inherit',
      fontSize: 11,
      attributionLogo: true,
      panes: { separatorColor: borderColor.value, separatorHoverColor: withAlpha('#2962ff', 0.3) },
    },
    grid: {
      vertLines: { color: gridColor.value },
      horzLines: { color: gridColor.value },
    },
    crosshair: { mode: CrosshairMode.Normal },
    rightPriceScale: { visible: !leftLabels, borderColor: borderColor.value },
    leftPriceScale: { visible: leftLabels, borderColor: borderColor.value },
    timeScale: {
      borderColor: borderColor.value,
      timeVisible: true,
      secondsVisible: false,
      rightOffset: 5,
      tickMarkFormatter: tickMark,
    },
    localization: { timeFormatter: (t: Time) => formatTime(t) },
  });
  chart.subscribeCrosshairMove(onCrosshairMove);
  // Pane heights change with the container: keep each pane's legend at the top of its pane
  resizeObserver = new ResizeObserver(() => requestAnimationFrame(() => setLegend(hoverTime)));
  resizeObserver.observe(container.value);
  buildSeries(true);
}

function priceScaleId() {
  return props.labelSide === 'left' ? 'left' : 'right';
}

/** (Re)create all series from the dataset and plot config. */
function buildSeries(initial: boolean) {
  if (!chart || !hasData.value) return;
  const ds = props.dataset;
  const columns = ds.columns;
  const col = (name: string) => columns.indexOf(name);
  const colDate = col('__date_ts');
  const [colOpen, colHigh, colLow, colClose, colVolume] = [
    'open',
    'high',
    'low',
    'close',
    'volume',
  ].map(col) as [number, number, number, number, number];
  if (colDate < 0 || colOpen < 0) return;

  // Remove previous series (keeps the chart, its zoom and panes' sizes where possible)
  for (const s of indicatorSeries) chart.removeSeries(s.series);
  indicatorSeries = [];
  // markers and price lines belong to the candle series: drop them with it
  markers?.detach();
  markers = undefined;
  priceLines = [];
  if (candleSeries) chart.removeSeries(candleSeries);
  if (volumeSeries) chart.removeSeries(volumeSeries);
  while (chart.panes().length > 1) chart.removePane(chart.panes().length - 1);

  const rows: number[][] = props.heikinAshi
    ? heikinAshiDataset(columns.slice(), ds.data as number[][])
    : (ds.data as number[][]);

  // Strictly increasing times (Lightweight Charts requires it)
  const ordered: number[][] = [];
  let lastTs = -1;
  for (const r of rows) {
    const ts = r[colDate];
    if (typeof ts !== 'number' || ts <= lastTs) continue;
    ordered.push(r);
    lastTs = ts;
  }

  const { precision, minMove } = pricePrecision(ordered.map((r) => r[colClose] as number));
  const scaleId = priceScaleId();

  candleSeries = chart.addSeries(CandlestickSeries, {
    upColor: props.colorUp,
    downColor: props.colorDown,
    borderUpColor: props.colorUp,
    borderDownColor: props.colorDown,
    wickUpColor: props.colorUp,
    wickDownColor: props.colorDown,
    priceScaleId: scaleId,
    priceFormat: { type: 'price', precision, minMove },
  });
  candleSeries.setData(
    ordered.map((r) => ({
      time: toTime(r[colDate] as number),
      open: r[colOpen] as number,
      high: r[colHigh] as number,
      low: r[colLow] as number,
      close: r[colClose] as number,
    })),
  );
  candleSeries.priceScale().applyOptions({ scaleMargins: { top: 0.08, bottom: 0.22 } });

  if (colVolume >= 0) {
    volumeSeries = chart.addSeries(HistogramSeries, {
      priceScaleId: 'volume',
      priceFormat: { type: 'volume' },
      lastValueVisible: false,
      priceLineVisible: false,
    });
    volumeSeries
      .priceScale()
      .applyOptions({ scaleMargins: { top: 0.82, bottom: 0 }, visible: false });
    volumeSeries.setData(
      ordered.map((r) => ({
        time: toTime(r[colDate] as number),
        value: (r[colVolume] as number) ?? 0,
        color: withAlpha(
          (r[colClose] as number) >= (r[colOpen] as number) ? props.colorUp : props.colorDown,
          0.45,
        ),
      })),
    );
  }

  const addIndicator = (key: string, cfg: IndicatorConfig, paneIndex: number, paneName: string) => {
    const c = col(key);
    if (c < 0 || !chart) return;
    const opacity = Number((cfg as { opacity?: number }).opacity);
    const baseColor = cfg.color || randomColor();
    // plot_config may carry an opacity (not in the IndicatorConfig type)
    const color = opacity > 0 && opacity < 1 ? withAlpha(baseColor, opacity) : baseColor;
    let series: ISeriesApi<SeriesType>;
    const common = {
      priceScaleId: scaleId,
      lastValueVisible: false,
      priceLineVisible: false,
      title: '',
      priceFormat: paneIndex === 0 ? { type: 'price' as const, precision, minMove } : undefined,
    };
    if (cfg.type === ChartType.bar) {
      series = chart.addSeries(HistogramSeries, { ...common, color }, paneIndex);
    } else if (cfg.type === ChartType.scatter) {
      series = chart.addSeries(
        LineSeries,
        {
          ...common,
          color,
          lineVisible: false,
          pointMarkersVisible: true,
          pointMarkersRadius: cfg.scatterSymbolSize ?? 2,
          crosshairMarkerVisible: false,
        },
        paneIndex,
      );
    } else {
      series = chart.addSeries(
        LineSeries,
        {
          ...common,
          color,
          // plot_config may carry a line width (not in the IndicatorConfig type)
          lineWidth: Math.min(4, Math.max(1, Number((cfg as { width?: number }).width) || 1)) as
            | 1
            | 2
            | 3
            | 4,
          crosshairMarkerVisible: false,
        },
        paneIndex,
      );
    }
    series.setData(
      ordered.map((r) => {
        const v = plotValue(r[c]);
        const time = toTime(r[colDate] as number);
        return v !== undefined ? { time, value: v } : { time };
      }),
    );
    if (hidden.value.has(key)) series.applyOptions({ visible: false });
    indicatorSeries.push({ key, pane: paneName, paneIndex, color, col: c, series });
  };

  for (const [key, cfg] of Object.entries(props.plotConfig.main_plot ?? {})) {
    addIndicator(key, cfg, 0, '');
  }

  // Subplots without any of their columns in this dataset are left out
  const subplots = Object.entries(props.plotConfig.subplots ?? {}).filter(([, value]) =>
    Object.keys(value).some((c) => columns.includes(c)),
  );
  subplots.forEach(([name, value], i) => {
    for (const [key, cfg] of Object.entries(value)) addIndicator(key, cfg, i + 1, name);
  });
  const panes = chart.panes();
  panes[0]?.setStretchFactor(Math.max(2, subplots.length * 0.9 + 1.5));
  for (let i = 1; i < panes.length; i++) panes[i]?.setStretchFactor(1);

  updateMarkers(ordered, colDate);
  updatePriceLines();
  setLegend(undefined);
  // pane heights are known after the next layout
  requestAnimationFrame(() => setLegend(hoverTime));

  if (initial) {
    const count = Math.max(20, props.startCandleCount || 100);
    const n = ordered.length;
    chart.timeScale().setVisibleLogicalRange({ from: Math.max(0, n - count - 2), to: n + 3 });
  }
}

/** Entry / exit signals from the dataset and the trades' orders as candle markers. */
function updateMarkers(ordered?: number[][], colDateIn?: number) {
  if (!candleSeries || !hasData.value) return;
  const ds = props.dataset;
  const columns = ds.columns;
  const colDate = colDateIn ?? columns.indexOf('__date_ts');
  const rows = ordered ?? (ds.data as number[][]);
  const showTags = props.plotConfig.options?.showTags !== false;
  const colEnterTag = columns.indexOf('enter_tag');
  const colExitTag = columns.indexOf('exit_tag');
  const signalCols: {
    col: number;
    position: 'belowBar' | 'aboveBar';
    shape: 'arrowUp' | 'arrowDown';
    color: string;
    tagCol: number;
  }[] = [
    {
      col: columns.findIndex((c) => c === '_buy_signal_close' || c === '_enter_long_signal_close'),
      position: 'belowBar',
      shape: 'arrowUp',
      color: ENTRY_COLOR,
      tagCol: colEnterTag,
    },
    {
      col: columns.findIndex((c) => c === '_sell_signal_close' || c === '_exit_long_signal_close'),
      position: 'aboveBar',
      shape: 'arrowDown',
      color: EXIT_COLOR,
      tagCol: colExitTag,
    },
    {
      col: columns.indexOf('_enter_short_signal_close'),
      position: 'aboveBar',
      shape: 'arrowDown',
      color: ENTRY_COLOR,
      tagCol: colEnterTag,
    },
    {
      col: columns.indexOf('_exit_short_signal_close'),
      position: 'belowBar',
      shape: 'arrowUp',
      color: EXIT_COLOR,
      tagCol: colExitTag,
    },
  ];

  const list: SeriesMarker<Time>[] = [];
  for (const r of rows) {
    const ts = r[colDate];
    if (typeof ts !== 'number') continue;
    for (const s of signalCols) {
      if (s.col < 0) continue;
      const v = r[s.col];
      if (v === null || v === undefined || (typeof v === 'number' && !Number.isFinite(v))) continue;
      const tag = s.tagCol >= 0 ? r[s.tagCol] : undefined;
      list.push({
        time: toTime(ts),
        position: s.position,
        shape: s.shape,
        color: s.color,
        size: 0.6,
        text: showTags && tag ? String(tag).substring(0, 30) : undefined,
      });
    }
  }

  // Trades: entry, position adjustments and exit at the order's fill price
  const tfMs = ds.timeframe_ms || 60_000;
  const startTs = ds.data_start_ts;
  const stopTs = ds.data_stop_ts + tfMs;
  const roundTf = (ts: number) => Math.floor(ts / tfMs) * tfMs;
  for (const trade of filteredTrades.value) {
    const color = trade.is_short ? SHORT_TRADE_COLOR : LONG_TRADE_COLOR;
    const orders = trade.orders ?? [];
    orders.forEach((order, j) => {
      const orderTs =
        order.order_filled_timestamp ??
        ('order_timestamp' in order ? order.order_timestamp : trade.open_timestamp);
      if (!orderTs) return;
      const isEntry = j === 0;
      const isExit =
        !isEntry && j === orders.length - 1 && !trade.is_open && !!trade.close_timestamp;
      const ts = roundTf(
        isEntry
          ? (trade.open_fill_timestamp ?? trade.open_timestamp)
          : isExit
            ? trade.close_timestamp!
            : orderTs,
      );
      if (ts < startTs || ts > stopTs) return;
      if (
        !isEntry &&
        !isExit &&
        order.ft_order_side === 'stoploss' &&
        !('filled' in order && (order.filled ?? 0) > 0)
      )
        return;
      const buy = order.ft_order_side === 'buy';
      let text = '';
      if (isEntry)
        text = `${trade.is_short ? 'Short' : 'Long'}${order.order_filled_timestamp ? '' : ' (open)'}`;
      else if (isExit) text = formatPercent(trade.profit_ratio, 2);
      list.push({
        time: toTime(ts),
        position: 'atPriceMiddle',
        price: order.safe_price,
        shape: isEntry || isExit ? (buy ? 'arrowUp' : 'arrowDown') : 'circle',
        color: isExit ? ((trade.profit_ratio ?? 0) >= 0 ? props.colorUp : props.colorDown) : color,
        size: isEntry || isExit ? 1.6 : 0.8,
        text,
      });
    });
  }
  list.sort((a, b) => (a.time as number) - (b.time as number));
  if (markers) markers.setMarkers(list);
  else markers = createSeriesMarkers(candleSeries, list);
}

/** Price lines for an open trade on this pair: entry, stop-loss, liquidation, current rate. */
function updatePriceLines() {
  if (!candleSeries) return;
  for (const l of priceLines) candleSeries.removePriceLine(l);
  priceLines = [];
  const open = filteredTrades.value.find((t) => t.is_open);
  if (!open) return;
  const add = (
    price: number | undefined | null,
    color: string,
    title: string,
    style = LineStyle.Dashed,
  ) => {
    if (!candleSeries || typeof price !== 'number' || !Number.isFinite(price) || price <= 0) return;
    priceLines.push(
      candleSeries.createPriceLine({
        price,
        color,
        lineWidth: 1,
        lineStyle: style,
        axisLabelVisible: true,
        title,
      }),
    );
  };
  add(
    open.open_rate,
    open.is_short ? SHORT_TRADE_COLOR : LONG_TRADE_COLOR,
    `${open.is_short ? 'Short' : 'Long'} entry`,
    LineStyle.Solid,
  );
  add(open.stop_loss_abs, STOPLOSS_COLOR, 'Stop-loss');
  add(open.liquidation_price, LIQUIDATION_COLOR, 'Liquidation');
  if (props.showCurrentPrice)
    add(open.current_rate, CURRENT_PRICE_COLOR, 'Current', LineStyle.Dotted);
}

function onCrosshairMove(param: MouseEventParams<Time>) {
  hoverTime = param.time;
  setLegend(param.time);
}

/** Fill the legend for the candle at `time` (or the last candle). */
function setLegend(time: Time | undefined) {
  if (!hasData.value) return;
  const ds = props.dataset;
  const columns = ds.columns;
  const colDate = columns.indexOf('__date_ts');
  const data = ds.data as number[][];
  if (!data.length || colDate < 0) {
    legend.value = undefined;
    return;
  }
  let row = data[data.length - 1];
  let prev = data[data.length - 2];
  if (time !== undefined) {
    const ms = (time as number) * 1000;
    // data is sorted by time: binary search
    let lo = 0;
    let hi = data.length - 1;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if ((data[mid]?.[colDate] as number) < ms) lo = mid + 1;
      else hi = mid;
    }
    if (data[lo]?.[colDate] === ms) {
      row = data[lo];
      prev = data[lo - 1];
    }
  }
  if (!row) return;
  const ha = props.heikinAshi;
  const get = (name: string) => row?.[columns.indexOf(name)];
  const o = get('open') as number;
  const c = get('close') as number;
  const prevClose = prev?.[columns.indexOf('close')] as number | undefined;
  const changeBase = typeof prevClose === 'number' ? prevClose : o;
  const change = typeof c === 'number' && changeBase ? (c / changeBase - 1) * 100 : 0;
  // Each pane's legend sits at the top of its pane, as in TradingView
  const heights = chart?.panes().map((p) => p.getHeight()) ?? [];
  const paneTop = (i: number) => heights.slice(0, i).reduce((a, b) => a + b, 0) + i;
  const panes = new Map<string, LegendRow>();
  for (const s of indicatorSeries) {
    if (!panes.has(s.pane))
      panes.set(s.pane, { pane: s.pane, top: paneTop(s.paneIndex), items: [] });
    panes.get(s.pane)!.items.push({ name: s.key, color: s.color, value: fmt(row[s.col], 6) });
  }
  legend.value = {
    time: formatTime(toTime(row[colDate] as number)),
    o: fmt(o, 8),
    h: fmt(get('high'), 8),
    l: fmt(get('low'), 8),
    c: fmt(c, 8),
    v: fmtVolume(get('volume')),
    change: `${change >= 0 ? '+' : ''}${change.toFixed(2)}%${ha ? ' (HA)' : ''}`,
    up: change >= 0,
    panes: [...panes.values()],
  };
}

function updateSliderPosition() {
  if (!chart || !props.sliderPosition || !hasData.value) return;
  const tf = props.dataset.timeframe_ms;
  const start = props.sliderPosition.startValue - tf * 40;
  const end = props.sliderPosition.endValue
    ? props.sliderPosition.endValue + tf * 40
    : props.sliderPosition.startValue + tf * 80;
  try {
    chart.timeScale().setVisibleRange({ from: toTime(start), to: toTime(end) });
  } catch {
    // range outside the loaded data: ignore
  }
}

onMounted(() => {
  createChartInstance();
  updateSliderPosition();
});

onBeforeUnmount(() => destroyChart());

// Look and layout: rebuild the chart
watch(
  [
    () => props.useUTC,
    () => props.theme,
    () => props.labelSide,
    () => props.colorUp,
    () => props.colorDown,
  ],
  () => createChartInstance(),
);

// Data: rebuild the series, keep the zoom
watch([() => props.dataset, () => props.heikinAshi, () => props.plotConfig], () => {
  if (!chart) createChartInstance();
  else buildSeries(false);
});

watch(
  [
    () =>
      filteredTrades.value
        .map((t) => `${t.trade_id}:${t.is_open}:${t.orders?.length}:${t.stop_loss_abs}`)
        .join(','),
    () => props.showCurrentPrice,
    () => filteredTrades.value.find((t) => t.is_open)?.current_rate,
  ],
  () => {
    updateMarkers();
    updatePriceLines();
  },
);

watch(
  () => props.sliderPosition,
  () => updateSliderPosition(),
);
</script>

<template>
  <div class="ft-tvchart h-full w-full">
    <div ref="container" class="ft-tvchart-canvas" />
    <div v-if="legend" class="ft-tvchart-legend">
      <div class="ft-tvchart-legend-title">
        <span class="font-semibold">{{ dataset.pair }}</span>
        <span class="opacity-70">· {{ dataset.timeframe }} · {{ dataset.strategy }}</span>
        <span class="opacity-70">· {{ legend.time }}{{ useUTC ? ' UTC' : '' }}</span>
      </div>
      <div class="ft-tvchart-legend-ohlc">
        <span
          >O <b :class="legend.up ? 'is-up' : 'is-down'">{{ legend.o }}</b></span
        >
        <span
          >H <b :class="legend.up ? 'is-up' : 'is-down'">{{ legend.h }}</b></span
        >
        <span
          >L <b :class="legend.up ? 'is-up' : 'is-down'">{{ legend.l }}</b></span
        >
        <span
          >C <b :class="legend.up ? 'is-up' : 'is-down'">{{ legend.c }}</b></span
        >
        <b :class="legend.up ? 'is-up' : 'is-down'">{{ legend.change }}</b>
        <span
          >Vol <b>{{ legend.v }}</b></span
        >
      </div>
      <div
        v-for="p in legend.panes.filter((x) => !x.pane)"
        :key="p.pane"
        class="ft-tvchart-legend-pane"
      >
        <span
          v-for="it in p.items"
          :key="it.name"
          class="ft-tvchart-legend-item"
          :class="{ 'is-hidden': hidden.has(it.name) }"
          :title="hidden.has(it.name) ? 'Show' : 'Hide'"
          @click="toggleIndicator(it.name)"
        >
          <i :style="{ background: it.color }" />{{ it.name }} <b>{{ it.value }}</b>
        </span>
      </div>
    </div>
    <template v-if="legend">
      <div
        v-for="p in legend.panes.filter((x) => x.pane)"
        :key="p.pane"
        class="ft-tvchart-legend ft-tvchart-legend-sub"
        :style="{ top: `${p.top + 2}px` }"
      >
        <div class="ft-tvchart-legend-pane">
          <span
            class="ft-tvchart-legend-pane-name"
            title="Hide / show all in this pane"
            @click="togglePane(p.pane)"
            >{{ p.pane }}</span
          >
          <span
            v-for="it in p.items"
            :key="it.name"
            class="ft-tvchart-legend-item"
            :class="{ 'is-hidden': hidden.has(it.name) }"
            :title="hidden.has(it.name) ? 'Show' : 'Hide'"
            @click="toggleIndicator(it.name)"
          >
            <i :style="{ background: it.color }" />{{ it.name }} <b>{{ it.value }}</b>
          </span>
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped lang="css">
.ft-tvchart {
  position: relative;
  min-height: 200px;
}
.ft-tvchart-canvas {
  position: absolute;
  inset: 0;
}
.ft-tvchart-legend {
  position: absolute;
  top: 4px;
  left: 8px;
  z-index: 3;
  max-width: calc(100% - 90px);
  pointer-events: none;
  font-size: 12px;
  line-height: 1.45;
  font-variant-numeric: tabular-nums;
  color: v-bind(textColor);
}
.ft-tvchart-legend-ohlc {
  display: flex;
  flex-wrap: wrap;
  gap: 0 10px;
}
.ft-tvchart-legend-sub {
  font-size: 11px;
  line-height: 1.3;
}
.ft-tvchart-legend-sub .ft-tvchart-legend-pane,
.ft-tvchart-legend-title,
.ft-tvchart-legend-ohlc {
  background: v-bind(legendBg);
  border-radius: 3px;
  padding: 0 4px;
  width: fit-content;
}
.ft-tvchart-legend-pane {
  display: flex;
  flex-wrap: wrap;
  gap: 0 10px;
  opacity: 0.95;
}
.ft-tvchart-legend-pane-name {
  opacity: 0.6;
  pointer-events: auto;
  cursor: pointer;
}
.ft-tvchart-legend-item {
  pointer-events: auto;
  cursor: pointer;
  user-select: none;
}
.ft-tvchart-legend-item.is-hidden {
  opacity: 0.4;
  text-decoration: line-through;
}
.ft-tvchart-legend-item i {
  display: inline-block;
  width: 8px;
  height: 2px;
  margin-right: 4px;
  vertical-align: middle;
}
.ft-tvchart-legend b {
  font-weight: 600;
}
.is-up {
  color: v-bind('props.colorUp');
}
.is-down {
  color: v-bind('props.colorDown');
}
</style>
