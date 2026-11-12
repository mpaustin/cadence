import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Session } from "@supabase/supabase-js";
import maplibreWorkerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url";
import { api } from "./api";
import { formatElevationGain, formatMovingTime } from "./format";
import { detectRepeatedIntervals } from "./intervalDetection";
import {
  averageEstimatedPower,
  calculatePowerLoad,
  estimateRoadPowerSamples,
} from "./roadPowerEstimate";
import PowerSettingsModal, {
  type WorkoutPowerSettings,
} from "./PowerSettingsModal";
import WorkoutNameModal from "./WorkoutNameModal";

type MetricKey =
  | "hr"
  | "power"
  | "estimated_power_w"
  | "speed_mps"
  | "cadence"
  | "altitude_m"
  | "grade_pct"
  | "temperature_c";
type Sample = {
  t: number;
  latitude?: number;
  longitude?: number;
  distance_m?: number;
} & Partial<Record<MetricKey, number>>;
type Workout = {
  id: string;
  started_at: string;
  name: string;
  activity_type: string;
  distance_m: number | null;
  moving_time_s: number | null;
  elapsed_time_s: number | null;
  elevation_gain_m: number | null;
  avg_heart_rate_bpm: number | null;
  max_heart_rate_bpm: number | null;
  avg_power_w: number | null;
  avg_cadence_rpm: number | null;
  avg_speed_mps: number | null;
  calories: number | null;
};
type HeartRateZone = {
  zone: number;
  min_bpm: number;
  max_bpm: number | null;
  time_s: number | null;
};
type HeartRateZoneSnapshot = {
  training_method: string;
  sport: string;
  max_heart_rate_bpm: number | null;
  resting_heart_rate_bpm: number | null;
  lactate_threshold_heart_rate_bpm: number | null;
  zones: HeartRateZone[];
  captured_at: string;
};
type Detail = {
  workout: Workout;
  samples: Sample[];
  ftp: { effective_date: string; ftp_watts: number } | null;
  power_settings: WorkoutPowerSettings | null;
  heart_rate_zones: HeartRateZoneSnapshot | null;
};
type Metric = {
  key: MetricKey;
  label: string;
  unit: string;
  color: string;
  display: (value: number) => number;
  decimals: number;
};

const METRICS: Metric[] = [
  {
    key: "hr",
    label: "Heart rate",
    unit: "bpm",
    color: "#d75d58",
    display: (v) => v,
    decimals: 0,
  },
  {
    key: "power",
    label: "Power",
    unit: "W",
    color: "#9566c8",
    display: (v) => v,
    decimals: 0,
  },
  {
    key: "estimated_power_w",
    label: "Estimated power",
    unit: "W",
    color: "#9566c8",
    display: (v) => v,
    decimals: 0,
  },
  {
    key: "speed_mps",
    label: "Speed",
    unit: "mph",
    color: "#3987a8",
    display: (v) => v * 2.236936,
    decimals: 1,
  },
  {
    key: "cadence",
    label: "Cadence",
    unit: "rpm",
    color: "#bb7d36",
    display: (v) => v,
    decimals: 0,
  },
  {
    key: "altitude_m",
    label: "Elevation",
    unit: "ft",
    color: "#658750",
    display: (v) => v * 3.28084,
    decimals: 0,
  },
  {
    key: "grade_pct",
    label: "Grade",
    unit: "%",
    color: "#267d76",
    display: (v) => v,
    decimals: 1,
  },
  {
    key: "temperature_c",
    label: "Temperature",
    unit: "°F",
    color: "#9b6864",
    display: (v) => (v * 9) / 5 + 32,
    decimals: 0,
  },
];

function chartTime(seconds: number) {
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const remaining = Math.floor(seconds % 60);
  return hours
    ? `${hours}:${String(minutes).padStart(2, "0")}:${String(remaining).padStart(2, "0")}`
    : `${minutes}:${String(remaining).padStart(2, "0")}`;
}

function formatted(value: number, decimals: number) {
  return value.toLocaleString("en-US", {
    maximumFractionDigits: decimals,
    minimumFractionDigits: decimals,
  });
}

function hasMetric(samples: Sample[], metric: Metric) {
  return samples.some(
    (sample) =>
      Number.isFinite(sample.t) &&
      sample[metric.key] != null &&
      Number.isFinite(sample[metric.key]),
  );
}

type ChartPoint = { t: number; value: number; x: number; y: number };
type ChartSeries = {
  metric: Metric;
  points: ChartPoint[];
  path: string;
  min: number;
  max: number;
  average: number;
  count: number;
  rowTop: number;
  rowBottom: number;
};
const WIDTH = 1000;
const CHART_TOP = 38;
const CHART_ROW_HEIGHT = 108;
const CHART_BOTTOM = 8;

function nearestPoint<T extends { t: number }>(
  points: T[],
  time: number,
): T | null {
  if (!points.length) return null;
  let lo = 0;
  let hi = points.length;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (points[mid].t < time) lo = mid + 1;
    else hi = mid;
  }
  const next = points[Math.min(lo, points.length - 1)];
  const previous = points[Math.max(0, lo - 1)];
  const closest =
    Math.abs(next.t - time) < Math.abs(previous.t - time) ? next : previous;
  return Math.abs(closest.t - time) <= 30 ? closest : null;
}

function MetricChart({
  samples,
  metrics,
}: {
  samples: Sample[];
  metrics: Metric[];
}) {
  const [hoveredTime, setHoveredTime] = useState<number | null>(null);
  const [viewport, setViewport] = useState<[number, number] | null>(null);
  const [drag, setDrag] = useState<{ start: number; current: number } | null>(
    null,
  );
  const [chartWidth, setChartWidth] = useState(WIDTH);
  const chartElement = useRef<SVGSVGElement>(null);
  const dragStart = useRef<number | null>(null);
  useEffect(() => {
    const element = chartElement.current;
    if (!element) return;
    const observer = new ResizeObserver(([entry]) => {
      setChartWidth(
        Math.max(320, Math.min(WIDTH, Math.round(entry.contentRect.width))),
      );
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  const chart = useMemo(() => {
    const times = samples
      .map((sample) => sample.t)
      .filter((time) => Number.isFinite(time) && time >= 0)
      .sort((a, b) => a - b);
    const fullStart = times[0] ?? 0;
    const fullEnd = Math.max(fullStart + 1, times.at(-1) ?? 1);
    const rangeStart = viewport?.[0] ?? fullStart;
    const rangeEnd = viewport?.[1] ?? fullEnd;
    const rangeDuration = Math.max(1, rangeEnd - rangeStart);
    const compact = chartWidth < 560;
    const plotLeft = compact ? 92 : 142;
    const plotRight = chartWidth - (compact ? 50 : 92);
    const plotWidth = plotRight - plotLeft;
    const height = CHART_TOP + metrics.length * CHART_ROW_HEIGHT + CHART_BOTTOM;
    const gradePoints = samples
      .filter(
        (sample) =>
          Number.isFinite(sample.t) &&
          sample.grade_pct != null &&
          Number.isFinite(sample.grade_pct),
      )
      .filter((sample) => sample.t >= rangeStart && sample.t <= rangeEnd)
      .map((sample) => ({ t: sample.t, value: sample.grade_pct! }))
      .sort((a, b) => a.t - b.t);
    const series: ChartSeries[] = metrics.map((metric, rowIndex) => {
      const raw = samples
        .filter(
          (sample) =>
            Number.isFinite(sample.t) &&
            sample[metric.key] != null &&
            Number.isFinite(sample[metric.key]),
        )
        .map((sample) => ({
          t: sample.t,
          value: metric.display(sample[metric.key]!),
        }))
        .filter((point) => point.t >= rangeStart && point.t <= rangeEnd)
        .sort((a, b) => a.t - b.t);
      let min = raw[0]?.value ?? 0;
      let max = raw[0]?.value ?? 0;
      let total = 0;
      for (const point of raw) {
        min = Math.min(min, point.value);
        max = Math.max(max, point.value);
        total += point.value;
      }
      const average = raw.length ? total / raw.length : 0;
      const padding = Math.max(1, (max - min) * 0.08);
      const low =
        metric.key === "temperature_c" ||
        metric.key === "altitude_m" ||
        metric.key === "grade_pct"
          ? min - padding
          : Math.max(0, min - padding);
      const high = max + padding;
      const rowTop = CHART_TOP + rowIndex * CHART_ROW_HEIGHT;
      const rowBottom = rowTop + CHART_ROW_HEIGHT;
      const lineTop = rowTop + 13;
      const lineBottom = rowBottom - 13;
      const points = raw.map((point) => ({
        ...point,
        x: plotLeft + ((point.t - rangeStart) / rangeDuration) * plotWidth,
        y:
          lineTop +
          ((high - point.value) / Math.max(1, high - low)) *
            (lineBottom - lineTop),
      }));
      let previous: ChartPoint | null = null;
      const path = points
        .map((point) => {
          const command = previous && point.t - previous.t <= 30 ? "L" : "M";
          previous = point;
          return `${command}${point.x.toFixed(1)},${point.y.toFixed(1)}`;
        })
        .join(" ");
      return {
        metric,
        points,
        path,
        min,
        max,
        average,
        count: raw.length,
        rowTop,
        rowBottom,
      };
    });
    return {
      times: times.filter((time) => time >= rangeStart && time <= rangeEnd),
      fullStart,
      fullEnd,
      rangeStart,
      rangeEnd,
      rangeDuration,
      width: chartWidth,
      compact,
      plotLeft,
      plotRight,
      plotWidth,
      height,
      series,
      gradePoints,
    };
  }, [samples, metrics, viewport, chartWidth]);

  function pointerTime(event: React.PointerEvent<SVGSVGElement>) {
    const rect = event.currentTarget.getBoundingClientRect();
    const x = ((event.clientX - rect.left) / rect.width) * chart.width;
    return Math.max(
      chart.rangeStart,
      Math.min(
        chart.rangeEnd,
        chart.rangeStart +
          ((x - chart.plotLeft) / chart.plotWidth) * chart.rangeDuration,
      ),
    );
  }

  function trackPointer(event: React.PointerEvent<SVGSVGElement>) {
    const time = pointerTime(event);
    if (dragStart.current != null) {
      setDrag({ start: dragStart.current, current: time });
    }
    const times = chart.times;
    if (!times.length) return;
    let lo = 0;
    let hi = times.length;
    while (lo < hi) {
      const mid = (lo + hi) >>> 1;
      if (times[mid] < time) lo = mid + 1;
      else hi = mid;
    }
    const next = times[Math.min(lo, times.length - 1)];
    const previous = times[Math.max(0, lo - 1)];
    setHoveredTime(
      Math.abs(next - time) < Math.abs(previous - time) ? next : previous,
    );
  }

  function startSelection(event: React.PointerEvent<SVGSVGElement>) {
    if (event.button !== 0) return;
    const time = pointerTime(event);
    dragStart.current = time;
    setDrag({ start: time, current: time });
    event.currentTarget.setPointerCapture(event.pointerId);
  }

  function finishSelection(event: React.PointerEvent<SVGSVGElement>) {
    if (dragStart.current == null) return;
    const end = pointerTime(event);
    const start = dragStart.current;
    dragStart.current = null;
    setDrag(null);
    const low = Math.min(start, end);
    const high = Math.max(start, end);
    if (high - low < Math.max(3, chart.rangeDuration * 0.005)) return;
    setViewport([low, high]);
    setHoveredTime(null);
  }

  const hoverX =
    hoveredTime == null
      ? null
      : chart.plotLeft +
        ((hoveredTime - chart.rangeStart) / chart.rangeDuration) *
          chart.plotWidth;
  const selection = drag
    ? {
        x:
          chart.plotLeft +
          ((Math.min(drag.start, drag.current) - chart.rangeStart) /
            chart.rangeDuration) *
            chart.plotWidth,
        width:
          (Math.abs(drag.current - drag.start) / chart.rangeDuration) *
          chart.plotWidth,
      }
    : null;

  return (
    <div className="chart-shell">
      <div className="chart-head">
        <span>
          {viewport
            ? `${chartTime(chart.rangeStart)}–${chartTime(chart.rangeEnd)} · ${chartTime(chart.rangeDuration)}`
            : "Drag across the chart to inspect a segment"}
        </span>
        {hoveredTime != null && <strong>{chartTime(hoveredTime)}</strong>}
        {viewport && (
          <button
            className="chart-reset"
            type="button"
            onClick={() => {
              setViewport(null);
              setHoveredTime(null);
            }}
          >
            Show full ride
          </button>
        )}
      </div>
      <svg
        ref={chartElement}
        className="metric-chart"
        viewBox={`0 0 ${chart.width} ${chart.height}`}
        role="img"
        aria-label={`${metrics.map((metric) => metric.label).join(", ")} across workout time`}
        onPointerDown={startSelection}
        onPointerMove={trackPointer}
        onPointerUp={finishSelection}
        onPointerCancel={() => {
          dragStart.current = null;
          setDrag(null);
        }}
        onPointerLeave={() => {
          if (dragStart.current == null) setHoveredTime(null);
        }}
        onDoubleClick={() => {
          setViewport(null);
          setHoveredTime(null);
        }}
      >
        <rect
          x={chart.plotLeft}
          y={CHART_TOP}
          width={chart.plotWidth}
          height={metrics.length * CHART_ROW_HEIGHT}
          className="chart-plot-background"
        />
        {(chart.compact ? [0, 0.5, 1] : [0, 0.25, 0.5, 0.75, 1]).map(
          (fraction, index, ticks) => {
            const x = chart.plotLeft + fraction * chart.plotWidth;
            return (
              <g key={fraction}>
                <line
                  x1={x}
                  x2={x}
                  y1={CHART_TOP - 5}
                  y2={chart.height - CHART_BOTTOM}
                  className="chart-grid chart-grid-vertical"
                />
                <text
                  x={x}
                  y={23}
                  textAnchor={
                    index === 0
                      ? "start"
                      : index === ticks.length - 1
                        ? "end"
                        : "middle"
                  }
                  className="chart-tick"
                >
                  {chartTime(chart.rangeStart + fraction * chart.rangeDuration)}
                </text>
              </g>
            );
          },
        )}
        {chart.series.map((series) => (
          <g key={series.metric.key}>
            <line
              x1={0}
              x2={chart.width}
              y1={series.rowBottom}
              y2={series.rowBottom}
              className="chart-row-divider"
            />
            <circle
              cx={chart.compact ? 10 : 20}
              cy={series.rowTop + 28}
              r={5}
              fill={series.metric.color}
            />
            <text
              x={chart.compact ? 21 : 33}
              y={series.rowTop + 32}
              className="chart-metric-label"
            >
              {chart.compact && series.metric.key === "estimated_power_w"
                ? "Est. power"
                : chart.compact && series.metric.key === "temperature_c"
                  ? "Temp"
                  : series.metric.label}
            </text>
            <text
              x={chart.compact ? 10 : 20}
              y={series.rowTop + 57}
              className="chart-summary"
            >
              {series.count
                ? `Max ${formatted(series.max, series.metric.decimals)}${series.metric.unit === "%" ? "%" : ` ${series.metric.unit}`}`
                : "Max —"}
            </text>
            <text
              x={chart.compact ? 10 : 20}
              y={series.rowTop + 76}
              className="chart-summary"
            >
              {series.count
                ? `Avg ${formatted(series.average, series.metric.decimals)}${series.metric.unit === "%" ? "%" : ` ${series.metric.unit}`}`
                : "Avg —"}
            </text>
            <path
              d={series.path}
              fill="none"
              stroke={series.metric.color}
              strokeWidth="1.25"
              strokeDasharray={
                series.metric.key === "estimated_power_w" ? "6 4" : undefined
              }
              strokeLinejoin="round"
              strokeLinecap="round"
            />
            {series.points.length === 1 && (
              <circle
                cx={series.points[0].x}
                cy={series.points[0].y}
                r="4"
                fill={series.metric.color}
              />
            )}
            <text
              x={chart.width - (chart.compact ? 5 : 12)}
              y={series.rowTop + 52}
              textAnchor="end"
              className="chart-hover-value"
            >
              {(() => {
                if (hoveredTime == null) return "";
                const point = nearestPoint(series.points, hoveredTime);
                if (!point) return "—";
                const value = `${formatted(point.value, series.metric.decimals)}${series.metric.unit === "%" ? "%" : ` ${series.metric.unit}`}`;
                if (
                  series.metric.key !== "altitude_m" ||
                  metrics.some((metric) => metric.key === "grade_pct")
                )
                  return value;
                const grade = nearestPoint(chart.gradePoints, hoveredTime);
                return `${value}${grade ? ` · ${formatted(grade.value, 1)}%` : ""}`;
              })()}
            </text>
          </g>
        ))}
        {selection && selection.width > 0 && (
          <rect
            x={selection.x}
            y={CHART_TOP}
            width={selection.width}
            height={metrics.length * CHART_ROW_HEIGHT}
            className="chart-selection"
          />
        )}
        {hoverX != null && (
          <g>
            <line
              x1={hoverX}
              x2={hoverX}
              y1={CHART_TOP}
              y2={chart.height - CHART_BOTTOM}
              className="chart-crosshair"
            />
            {chart.series.map((series) => {
              const point = nearestPoint(series.points, hoveredTime!);
              return (
                point && (
                  <circle
                    key={series.metric.key}
                    cx={point.x}
                    cy={point.y}
                    r="5"
                    fill="#fff"
                    stroke={series.metric.color}
                    strokeWidth="2.5"
                  />
                )
              );
            })}
          </g>
        )}
      </svg>
    </div>
  );
}

const HEART_RATE_ZONE_COLORS = [
  "#a9a18f",
  "#7f936b",
  "#c59a4b",
  "#bc7440",
  "#c8564f",
];
const HEART_RATE_ZONE_NAMES = [
  "Warm up",
  "Easy",
  "Aerobic",
  "Threshold",
  "Maximum",
];

function HeartRateZones({ snapshot }: { snapshot: HeartRateZoneSnapshot }) {
  const [activeZone, setActiveZone] = useState<number | null>(null);
  const zones = [...snapshot.zones].sort((a, b) => a.zone - b.zone);
  const total = zones.reduce(
    (sum, zone) =>
      sum +
      (zone.time_s != null && Number.isFinite(zone.time_s)
        ? Math.max(0, zone.time_s)
        : 0),
    0,
  );
  if (!total) return null;

  return (
    <section
      className="heart-rate-zones"
      aria-labelledby="heart-rate-zones-title"
    >
      <div className="heart-rate-zones-head">
        <h2 id="heart-rate-zones-title">Heart rate zones</h2>
        <span>{chartTime(total)}</span>
      </div>
      <div
        className="heart-rate-zone-bar"
        aria-label="Heart rate zone distribution"
      >
        {zones.map((zone) => {
          const seconds = Math.max(0, zone.time_s ?? 0);
          if (!seconds) return null;
          const percentage = (seconds / total) * 100;
          return (
            <button
              type="button"
              className={
                activeZone != null && activeZone !== zone.zone ? "is-muted" : ""
              }
              key={zone.zone}
              style={{
                width: `${percentage}%`,
                backgroundColor: HEART_RATE_ZONE_COLORS[zone.zone - 1],
              }}
              aria-label={`Zone ${zone.zone}: ${formatted(percentage, 1)}%`}
              onMouseEnter={() => setActiveZone(zone.zone)}
              onMouseLeave={() => setActiveZone(null)}
              onFocus={() => setActiveZone(zone.zone)}
              onBlur={() => setActiveZone(null)}
            />
          );
        })}
      </div>
      <div className="heart-rate-zone-list">
        {zones.map((zone) => {
          const seconds = Math.max(0, zone.time_s ?? 0);
          const percentage = (seconds / total) * 100;
          const range =
            zone.max_bpm == null
              ? `${zone.min_bpm}+ bpm`
              : `${zone.min_bpm}–${zone.max_bpm} bpm`;
          return (
            <div
              className={`heart-rate-zone-row${activeZone != null && activeZone !== zone.zone ? " is-muted" : ""}`}
              key={zone.zone}
              tabIndex={0}
              onMouseEnter={() => setActiveZone(zone.zone)}
              onMouseLeave={() => setActiveZone(null)}
              onFocus={() => setActiveZone(zone.zone)}
              onBlur={() => setActiveZone(null)}
            >
              <span
                className="heart-rate-zone-dot"
                style={{
                  backgroundColor: HEART_RATE_ZONE_COLORS[zone.zone - 1],
                }}
              />
              <strong>Z{zone.zone}</strong>
              <span className="heart-rate-zone-name">
                {HEART_RATE_ZONE_NAMES[zone.zone - 1]}
              </span>
              <span className="heart-rate-zone-range">{range}</span>
              <strong className="heart-rate-zone-time">
                {chartTime(seconds)}
              </strong>
              <strong className="heart-rate-zone-percent">
                {formatted(percentage, 1)}%
              </strong>
            </div>
          );
        })}
      </div>
    </section>
  );
}

const MAP_WIDTH = 1000;
const MAP_HEIGHT = 460;
const MAP_PADDING = 34;

function elevationColor(ratio: number) {
  const low = [79, 138, 91];
  const middle = [215, 165, 59];
  const high = [199, 80, 63];
  const start = ratio <= 0.5 ? low : middle;
  const end = ratio <= 0.5 ? middle : high;
  const progress = ratio <= 0.5 ? ratio * 2 : (ratio - 0.5) * 2;
  return `rgb(${start.map((value, index) => Math.round(value + (end[index] - value) * progress)).join(", ")})`;
}

function routeElevationGradient(
  coordinates: Array<{
    latitude: number;
    longitude: number;
    altitude_m: number | null;
  }>,
  range: { minM: number; maxM: number },
) {
  const firstElevation = coordinates.find(
    (point) => point.altitude_m != null,
  )!.altitude_m!;
  let lastElevation = firstElevation;
  const elevations = coordinates.map((point) => {
    if (point.altitude_m != null) lastElevation = point.altitude_m;
    return lastElevation;
  });
  const cumulativeDistance = [0];
  for (let index = 1; index < coordinates.length; index += 1) {
    const previous = coordinates[index - 1];
    const point = coordinates[index];
    const latitudeScale = 111_320;
    const longitudeScale =
      latitudeScale *
      Math.cos((((previous.latitude + point.latitude) / 2) * Math.PI) / 180);
    const x = (point.longitude - previous.longitude) * longitudeScale;
    const y = (point.latitude - previous.latitude) * latitudeScale;
    cumulativeDistance.push(cumulativeDistance[index - 1] + Math.hypot(x, y));
  }
  const totalDistance = cumulativeDistance.at(-1)!;
  const step = Math.max(1, Math.ceil((coordinates.length - 1) / 160));
  const indices = Array.from(
    { length: Math.ceil((coordinates.length - 1) / step) + 1 },
    (_, index) => Math.min(index * step, coordinates.length - 1),
  );
  if (indices.at(-1) !== coordinates.length - 1)
    indices.push(coordinates.length - 1);

  const stops: Array<number | string> = [];
  let lastProgress = -1;
  indices.forEach((index) => {
    const progress =
      totalDistance > 0
        ? cumulativeDistance[index] / totalDistance
        : index / (coordinates.length - 1);
    if (progress <= lastProgress) return;
    const ratio = Math.max(
      0,
      Math.min(1, (elevations[index] - range.minM) / (range.maxM - range.minM)),
    );
    stops.push(progress, elevationColor(ratio));
    lastProgress = progress;
  });
  return [
    "interpolate",
    ["linear"],
    ["line-progress"],
    ...stops,
  ] as import("maplibre-gl").ExpressionSpecification;
}

function RouteMap({ samples }: { samples: Sample[] }) {
  const mapContainer = useRef<HTMLDivElement>(null);
  const [mapReady, setMapReady] = useState(false);
  const intervals = useMemo(() => detectRepeatedIntervals(samples), [samples]);
  const route = useMemo(() => {
    const coordinates = samples
      .filter(
        (sample) =>
          sample.latitude != null &&
          sample.longitude != null &&
          Number.isFinite(sample.latitude) &&
          Number.isFinite(sample.longitude) &&
          Math.abs(sample.latitude) <= 90 &&
          Math.abs(sample.longitude) <= 180,
      )
      .map((sample) => ({
        latitude: sample.latitude!,
        longitude: sample.longitude!,
        grade_pct:
          sample.grade_pct != null && Number.isFinite(sample.grade_pct)
            ? sample.grade_pct
            : null,
        altitude_m:
          sample.altitude_m != null && Number.isFinite(sample.altitude_m)
            ? sample.altitude_m
            : null,
      }));
    if (coordinates.length < 2) return null;

    const meanLatitude =
      coordinates.reduce((sum, point) => sum + point.latitude, 0) /
      coordinates.length;
    const longitudeScale = Math.cos((meanLatitude * Math.PI) / 180);
    const projected = coordinates.map((point) => ({
      x: point.longitude * longitudeScale,
      y: point.latitude,
    }));
    const xs = projected.map((point) => point.x);
    const ys = projected.map((point) => point.y);
    const minX = Math.min(...xs);
    const maxX = Math.max(...xs);
    const minY = Math.min(...ys);
    const maxY = Math.max(...ys);
    const spanX = Math.max(maxX - minX, 0.000001);
    const spanY = Math.max(maxY - minY, 0.000001);
    const scale = Math.min(
      (MAP_WIDTH - MAP_PADDING * 2) / spanX,
      (MAP_HEIGHT - MAP_PADDING * 2) / spanY,
    );
    const offsetX = (MAP_WIDTH - spanX * scale) / 2;
    const offsetY = (MAP_HEIGHT - spanY * scale) / 2;
    const points = projected.map((point) => ({
      x: offsetX + (point.x - minX) * scale,
      y: MAP_HEIGHT - (offsetY + (point.y - minY) * scale),
    }));
    const path = points
      .map(
        (point, index) =>
          `${index === 0 ? "M" : "L"}${point.x.toFixed(1)},${point.y.toFixed(1)}`,
      )
      .join(" ");
    const elevations = coordinates
      .map((point) => point.altitude_m)
      .filter((altitude): altitude is number => altitude != null);
    const minElevationM = elevations.length ? Math.min(...elevations) : null;
    const maxElevationM = elevations.length ? Math.max(...elevations) : null;
    const elevationRange =
      minElevationM != null &&
      maxElevationM != null &&
      maxElevationM - minElevationM >= 1
        ? { minM: minElevationM, maxM: maxElevationM }
        : null;
    return { coordinates, points, path, elevationRange };
  }, [samples]);

  useEffect(() => {
    if (!route || !mapContainer.current) return;
    let cancelled = false;
    let map: import("maplibre-gl").Map | null = null;

    void import("maplibre-gl")
      .then((maplibre) => {
        if (cancelled || !mapContainer.current) return;
        maplibre.setWorkerUrl(maplibreWorkerUrl);
        const coordinates = route.coordinates.map(
          (point) => [point.longitude, point.latitude] as [number, number],
        );
        const routeGradient = route.elevationRange
          ? routeElevationGradient(route.coordinates, route.elevationRange)
          : null;
        const bounds = coordinates.reduce(
          (nextBounds, coordinate) => nextBounds.extend(coordinate),
          new maplibre.LngLatBounds(coordinates[0], coordinates[0]),
        );
        map = new maplibre.Map({
          container: mapContainer.current,
          style:
            import.meta.env.VITE_MAP_STYLE_URL ||
            "https://tiles.openfreemap.org/styles/positron",
          bounds,
          fitBoundsOptions: { padding: 54 },
          pitch: 42,
          bearing: -12,
          maxPitch: 75,
          scrollZoom: false,
          attributionControl: false,
          canvasContextAttributes: { antialias: true },
        });
        map.addControl(
          new maplibre.NavigationControl({
            showCompass: true,
            showZoom: true,
            visualizePitch: true,
          }),
          "top-right",
        );
        map.on("load", () => {
          if (!map || cancelled) return;
          const terrainSource = "workout-terrain";
          map.addSource(terrainSource, {
            type: "raster-dem",
            url:
              import.meta.env.VITE_MAP_TERRAIN_URL ||
              "https://tiles.mapterhorn.com/tilejson.json",
            tileSize: 512,
            encoding: "terrarium",
          });
          const firstSymbol = map
            .getStyle()
            .layers.find((layer) => layer.type === "symbol")?.id;
          map.addLayer(
            {
              id: "workout-hillshade",
              type: "hillshade",
              source: terrainSource,
              paint: {
                "hillshade-exaggeration": 0.45,
                "hillshade-shadow-color": "#5b4635",
                "hillshade-highlight-color": "#f4f0e7",
                "hillshade-accent-color": "#9d8065",
              },
            },
            firstSymbol,
          );
          map.setTerrain({ source: terrainSource, exaggeration: 1.25 });
          map.addSource("workout-route", {
            type: "geojson",
            lineMetrics: Boolean(routeGradient),
            data: {
              type: "Feature",
              properties: {},
              geometry: { type: "LineString", coordinates },
            },
          });
          map.addLayer({
            id: "workout-route-shadow",
            type: "line",
            source: "workout-route",
            layout: { "line-cap": "round", "line-join": "round" },
            paint: { "line-color": "#fbf8f1", "line-width": 9 },
          });
          map.addLayer({
            id: "workout-route-line",
            type: "line",
            source: "workout-route",
            layout: { "line-cap": "round", "line-join": "round" },
            paint: routeGradient
              ? { "line-gradient": routeGradient, "line-width": 5 }
              : { "line-color": "#8b4b2b", "line-width": 5 },
          });
          if (intervals.length) {
            map.addSource("detected-intervals", {
              type: "geojson",
              data: {
                type: "FeatureCollection",
                features: intervals.map((interval, index) => ({
                  type: "Feature",
                  properties: { interval: index + 1 },
                  geometry: {
                    type: "LineString",
                    coordinates: interval.coordinates,
                  },
                })),
              },
            });
            map.addLayer({
              id: "detected-intervals-shadow",
              type: "line",
              source: "detected-intervals",
              layout: { "line-cap": "round", "line-join": "round" },
              paint: { "line-color": "#fbf8f1", "line-width": 11 },
            });
            map.addLayer({
              id: "detected-intervals-line",
              type: "line",
              source: "detected-intervals",
              layout: { "line-cap": "round", "line-join": "round" },
              paint: { "line-color": "#d75d58", "line-width": 6 },
            });
          }
          const gradePoints = route.coordinates.filter(
            (point) => point.grade_pct != null,
          );
          const gradePopup = new maplibre.Popup({
            closeButton: false,
            closeOnClick: false,
            offset: 12,
            className: "route-grade-popup",
          });
          const showGrade = (event: {
            lngLat: { lat: number; lng: number };
            point: { x: number; y: number };
          }) => {
            if (!map || !gradePoints.length) return;
            const closest = gradePoints.reduce((nearest, point) => {
              const nearestPixel = map!.project([
                nearest.longitude,
                nearest.latitude,
              ]);
              const pointPixel = map!.project([
                point.longitude,
                point.latitude,
              ]);
              const nearestX = nearestPixel.x - event.point.x;
              const nearestY = nearestPixel.y - event.point.y;
              const pointX = pointPixel.x - event.point.x;
              const pointY = pointPixel.y - event.point.y;
              return pointX * pointX + pointY * pointY <
                nearestX * nearestX + nearestY * nearestY
                ? point
                : nearest;
            });
            const closestPixel = map.project([
              closest.longitude,
              closest.latitude,
            ]);
            if (
              Math.hypot(
                closestPixel.x - event.point.x,
                closestPixel.y - event.point.y,
              ) > 16
            ) {
              map.getCanvas().style.cursor = "";
              gradePopup.remove();
              return;
            }
            map.getCanvas().style.cursor = "crosshair";
            const elevation =
              closest.altitude_m == null
                ? ""
                : ` · Elevation ${formatted(closest.altitude_m * 3.28084, 0)} ft`;
            gradePopup
              .setLngLat([closest.longitude, closest.latitude])
              .setText(`Grade ${formatted(closest.grade_pct!, 1)}%${elevation}`)
              .addTo(map);
          };
          map.on("mousemove", showGrade);
          map.on("click", showGrade);
          map.on("mouseout", () => {
            if (map) map.getCanvas().style.cursor = "";
            gradePopup.remove();
          });
          map.addSource("workout-endpoints", {
            type: "geojson",
            data: {
              type: "FeatureCollection",
              features: [
                {
                  type: "Feature",
                  properties: { kind: "start" },
                  geometry: { type: "Point", coordinates: coordinates[0] },
                },
                {
                  type: "Feature",
                  properties: { kind: "finish" },
                  geometry: { type: "Point", coordinates: coordinates.at(-1)! },
                },
              ],
            },
          });
          map.addLayer({
            id: "workout-endpoints",
            type: "circle",
            source: "workout-endpoints",
            paint: {
              "circle-radius": 7,
              "circle-color": [
                "match",
                ["get", "kind"],
                "start",
                "#658750",
                "#8b4b2b",
              ],
              "circle-stroke-color": "#fbf8f1",
              "circle-stroke-width": 3,
            },
          });
          setMapReady(true);
        });
      })
      .catch(() => setMapReady(false));

    return () => {
      cancelled = true;
      map?.remove();
      setMapReady(false);
    };
  }, [route, intervals]);

  if (!route) return null;
  const start = route.points[0];
  const finish = route.points.at(-1)!;
  return (
    <section className="route-section" aria-label="Workout route">
      <h2>Route</h2>
      <div className="route-map-shell">
        <svg
          className={`route-map route-map-fallback${mapReady ? " is-hidden" : ""}`}
          viewBox={`0 0 ${MAP_WIDTH} ${MAP_HEIGHT}`}
          role="img"
          aria-label="Map of the recorded workout route"
        >
          <defs>
            <pattern
              id="route-grid"
              width="50"
              height="50"
              patternUnits="userSpaceOnUse"
            >
              <path d="M 50 0 L 0 0 0 50" className="route-grid-line" />
            </pattern>
          </defs>
          <rect width={MAP_WIDTH} height={MAP_HEIGHT} fill="url(#route-grid)" />
          <path d={route.path} className="route-line-shadow" />
          <path d={route.path} className="route-line" />
          <circle cx={start.x} cy={start.y} r="10" className="route-start" />
          <circle cx={finish.x} cy={finish.y} r="10" className="route-finish" />
        </svg>
        <div
          ref={mapContainer}
          className={`terrain-route-map${mapReady ? " is-ready" : ""}`}
          aria-label="Interactive topographic map of the recorded workout route"
        />
        {route.elevationRange && (
          <div
            className="route-elevation-legend"
            aria-label={`Route colors show elevation from ${formatted(route.elevationRange.minM * 3.28084, 0)} to ${formatted(route.elevationRange.maxM * 3.28084, 0)} feet`}
          >
            <span>{formatted(route.elevationRange.minM * 3.28084, 0)} ft</span>
            <span>{formatted(route.elevationRange.maxM * 3.28084, 0)} ft</span>
            <i aria-hidden="true" />
          </div>
        )}
        <div className="route-legend" aria-hidden="true">
          {intervals.length > 0 && (
            <span>
              <i className="route-interval" />
              Intervals
            </span>
          )}
          <span>
            <i className="route-start" />
            Start
          </span>
          <span>
            <i className="route-finish" />
            Finish
          </span>
        </div>
      </div>
      <div className="route-attribution">
        Map data: <a href="https://mapterhorn.com/attribution">Mapterhorn</a>
        {" · "}
        <a href="https://openfreemap.org">OpenFreeMap</a>
        {" · "}
        <a href="https://www.openmaptiles.org">OpenMapTiles</a>
        {" · "}
        <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>
      </div>
      {intervals.length > 0 && (
        <section className="detected-intervals" aria-label="Detected intervals">
          <div className="detected-intervals-heading">
            <h3>Detected intervals</h3>
            <span>{intervals.length}</span>
          </div>
          <div className="detected-intervals-table-shell">
            <table>
              <thead>
                <tr>
                  <th>Interval</th>
                  <th>Start</th>
                  <th>Duration</th>
                  <th>Distance</th>
                  <th>Avg grade</th>
                  <th>Avg heart rate</th>
                </tr>
              </thead>
              <tbody>
                {intervals.map((interval, index) => (
                  <tr key={`${interval.startT}-${interval.endT}`}>
                    <td>{index + 1}</td>
                    <td>{chartTime(interval.startT)}</td>
                    <td>{chartTime(interval.durationS)}</td>
                    <td>
                      {interval.distanceM == null
                        ? "—"
                        : `${formatted(interval.distanceM / 1609.344, 2)} mi`}
                    </td>
                    <td>
                      {interval.avgGradePct == null
                        ? "—"
                        : `${formatted(interval.avgGradePct, 1)}%`}
                    </td>
                    <td>
                      {interval.avgHeartRateBpm == null
                        ? "—"
                        : `${formatted(interval.avgHeartRateBpm, 0)} bpm`}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </section>
  );
}

export default function WorkoutDetail({
  session,
  workoutId,
  onBack,
  onSignOut,
}: {
  session: Session;
  workoutId: string;
  onBack: () => void;
  onSignOut: () => void;
}) {
  const [detail, setDetail] = useState<Detail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [selectedKeys, setSelectedKeys] = useState<MetricKey[]>(["hr"]);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [nameOpen, setNameOpen] = useState(false);
  const load = useCallback(async () => {
    setLoading(true);
    try {
      const nextDetail = await api<Detail>(
        `/api/workouts/${workoutId}`,
        session.access_token,
      );
      setDetail(nextDetail);
      const firstAvailable = METRICS.find((metric) =>
        hasMetric(nextDetail.samples, metric),
      );
      setSelectedKeys(firstAvailable ? [firstAvailable.key] : []);
      setError("");
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : "Could not load workout.",
      );
    } finally {
      setLoading(false);
    }
  }, [workoutId, session.access_token]);
  useEffect(() => {
    void load();
  }, [load]);

  const workout = detail?.workout;
  const samples = detail?.samples ?? [];
  const ftp = detail?.ftp ?? null;
  const powerSettings = detail?.power_settings ?? null;
  const heartRateZones = detail?.heart_rate_zones ?? null;
  const canEstimate =
    workout?.avg_power_w == null &&
    !samples.some((sample) => sample.power != null) &&
    samples.some(
      (sample) => sample.speed_mps != null && sample.grade_pct != null,
    );
  const chartSamples = useMemo(
    () =>
      powerSettings && canEstimate
        ? estimateRoadPowerSamples(samples, powerSettings)
        : samples,
    [samples, powerSettings, canEstimate],
  );
  const estimatedAvgPower = canEstimate
    ? averageEstimatedPower(chartSamples)
    : null;
  const powerLoad = ftp
    ? calculatePowerLoad(chartSamples, ftp.ftp_watts)
    : null;
  const powerLoadIsEstimated =
    !samples.some(
      (sample) => sample.power != null && Number.isFinite(sample.power),
    ) &&
    chartSamples.some(
      (sample) =>
        sample.estimated_power_w != null &&
        Number.isFinite(sample.estimated_power_w),
    );
  const availableMetrics = METRICS.filter((metric) =>
    hasMetric(chartSamples, metric),
  );
  const selectedMetrics = availableMetrics.filter((metric) =>
    selectedKeys.includes(metric.key),
  );
  const maxGrade = samples.reduce<number | null>((max, sample) => {
    const grade = sample.grade_pct;
    if (grade == null || !Number.isFinite(grade)) return max;
    return max == null ? grade : Math.max(max, grade);
  }, null);
  const primaryStats = workout
    ? [
        workout.distance_m != null && {
          label: "Distance",
          value: `${formatted(workout.distance_m / 1609.344, 1)} mi`,
        },
        workout.moving_time_s != null && {
          label: "Moving time",
          value: formatMovingTime(workout.moving_time_s),
        },
        workout.avg_speed_mps != null && {
          label: "Avg speed",
          value: `${formatted(workout.avg_speed_mps * 2.236936, 1)} mph`,
        },
        workout.elevation_gain_m != null && {
          label: "Elevation gain",
          value: formatElevationGain(workout.elevation_gain_m),
        },
        workout.avg_power_w != null && {
          label: "Avg power",
          value: `${workout.avg_power_w} W`,
          estimated: false,
        },
        estimatedAvgPower != null && {
          label: "Avg power",
          value: `${estimatedAvgPower} W`,
          estimated: true,
        },
      ].filter(
        (item): item is { label: string; value: string; estimated?: boolean } =>
          Boolean(item),
      )
    : [];
  const secondaryStats = workout
    ? [
        workout.avg_heart_rate_bpm != null && {
          label: "Avg HR",
          value: `${workout.avg_heart_rate_bpm} bpm`,
        },
        workout.max_heart_rate_bpm != null && {
          label: "Max HR",
          value: `${workout.max_heart_rate_bpm} bpm`,
        },
        {
          label: "Max grade",
          value: maxGrade == null ? "—" : `${formatted(maxGrade, 1)}%`,
        },
        powerLoad != null && {
          label: "Power load",
          value: `${formatted(powerLoad, 1)}%`,
          estimated: powerLoadIsEstimated,
        },
        workout.avg_cadence_rpm != null && {
          label: "Avg cadence",
          value: `${formatted(workout.avg_cadence_rpm, 0)} rpm`,
        },
        workout.calories != null && {
          label: "Calories",
          value: workout.calories.toLocaleString(),
        },
      ].filter(
        (item): item is { label: string; value: string; estimated?: boolean } =>
          Boolean(item),
      )
    : [];

  return (
    <div className="app-shell">
      <header className="topbar">
        <a
          className="brand"
          href="/"
          onClick={(event) => {
            if (
              event.button !== 0 ||
              event.metaKey ||
              event.ctrlKey ||
              event.shiftKey ||
              event.altKey
            )
              return;
            event.preventDefault();
            onBack();
          }}
        >
          <span className="brand-mark">C</span>
          <span>CADENCE</span>
        </a>
        <div className="top-actions">
          <span className="user-email">{session.user.email}</span>
          <button className="text-button" onClick={onSignOut}>
            Sign out <span aria-hidden>↗</span>
          </button>
        </div>
      </header>
      <main className="dashboard detail-main">
        <a
          className="back-link"
          href="/"
          onClick={(event) => {
            if (
              event.button !== 0 ||
              event.metaKey ||
              event.ctrlKey ||
              event.shiftKey ||
              event.altKey
            )
              return;
            event.preventDefault();
            onBack();
          }}
        >
          ← Workouts
        </a>
        {loading && <p className="detail-state">Loading workout…</p>}
        {error && (
          <p className="error-box" role="alert">
            {error} <button onClick={() => void load()}>Retry</button>
          </p>
        )}
        {workout && !loading && (
          <>
            <div className="detail-heading">
              <div>
                <div className="workout-title-row">
                  <h1>{workout.name}</h1>
                  <button
                    type="button"
                    className="workout-name-edit"
                    aria-label="Edit workout name"
                    title="Edit workout name"
                    onClick={() => setNameOpen(true)}
                  >
                    <svg
                      width="20"
                      height="20"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="1.75"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      aria-hidden="true"
                    >
                      <path d="m16 3 5 5-12 12-6 1 1-6Z" />
                      <path d="m14 5 5 5" />
                    </svg>
                  </button>
                </div>
                <p>
                  {new Date(workout.started_at).toLocaleString("en-US", {
                    weekday: "long",
                    month: "long",
                    day: "numeric",
                    year: "numeric",
                    hour: "numeric",
                    minute: "2-digit",
                  })}
                </p>
              </div>
              <span className="type-tag">{workout.activity_type}</span>
            </div>
            <section className="stat-panel" aria-label="Workout statistics">
              {[...primaryStats, ...secondaryStats].map((stat) => (
                <div className="stat-item" key={stat.label}>
                  <span>{stat.label}</span>
                  <div className="stat-value">
                    <strong>{stat.value}</strong>
                    {stat.estimated && <small>EST</small>}
                  </div>
                </div>
              ))}
            </section>
            <section className="metric-section" aria-label="Workout metrics">
              {availableMetrics.length ? (
                <>
                  <div
                    className="metric-options"
                    role="group"
                    aria-label="Chart metrics, choose up to three"
                  >
                    {availableMetrics.map((metric) => (
                      <label className="metric-option" key={metric.key}>
                        <input
                          type="checkbox"
                          checked={selectedKeys.includes(metric.key)}
                          disabled={
                            !selectedKeys.includes(metric.key) &&
                            selectedKeys.length >= 3
                          }
                          style={{ accentColor: metric.color }}
                          onChange={() =>
                            setSelectedKeys((current) =>
                              current.includes(metric.key)
                                ? current.filter((key) => key !== metric.key)
                                : current.length < 3
                                  ? [...current, metric.key]
                                  : current,
                            )
                          }
                        />
                        <span
                          className="metric-swatch"
                          style={{ backgroundColor: metric.color }}
                        />
                        {metric.label}
                      </label>
                    ))}
                    <span className="metric-limit">
                      {selectedKeys.length}/3 selected
                    </span>
                    {canEstimate && (
                      <button
                        className="estimate-settings"
                        type="button"
                        onClick={() => setSettingsOpen(true)}
                      >
                        {powerSettings
                          ? "Ride power settings"
                          : "Add weights for this ride"}
                      </button>
                    )}
                  </div>
                  {selectedMetrics.length ? (
                    <MetricChart
                      samples={chartSamples}
                      metrics={selectedMetrics}
                    />
                  ) : (
                    <p className="detail-state">
                      Select a metric to view the chart.
                    </p>
                  )}
                  {selectedKeys.includes("estimated_power_w") &&
                    powerSettings && (
                      <p className="estimate-note">
                        Road-load estimate from speed and grade using{" "}
                        {Math.round(powerSettings.rider_weight_kg * 2.20462)} lb
                        rider and{" "}
                        {Math.round(powerSettings.bike_weight_kg * 2.20462)} lb
                        bike. Assumes still air, solo riding, and road tires.{" "}
                        {ftp ? `Ride FTP: ${ftp.ftp_watts} W.` : ""}
                      </p>
                    )}
                </>
              ) : (
                <p className="detail-state">
                  No recorded metrics for this workout.
                </p>
              )}
            </section>
            {heartRateZones && <HeartRateZones snapshot={heartRateZones} />}
            <RouteMap samples={samples} />
          </>
        )}
      </main>
      {nameOpen && workout && (
        <WorkoutNameModal
          session={session}
          workoutId={workoutId}
          name={workout.name}
          onClose={() => setNameOpen(false)}
          onSaved={(name) =>
            setDetail((current) =>
              current
                ? { ...current, workout: { ...current.workout, name } }
                : current,
            )
          }
        />
      )}
      {settingsOpen && (
        <PowerSettingsModal
          session={session}
          workoutId={workoutId}
          settings={powerSettings}
          onClose={() => setSettingsOpen(false)}
          onSaved={(saved) =>
            setDetail((current) =>
              current ? { ...current, power_settings: saved } : current,
            )
          }
        />
      )}
    </div>
  );
}
